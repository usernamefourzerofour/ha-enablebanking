// Bank Statements: a netbank-style statement page in the Home Assistant sidebar.
// Plain web component, no build step. Data comes from the admin-only websocket
// commands in statement.py, which read the local archive (no bank calls).

const TEXT = {
  en: {
    title: "Statement",
    account: "Account",
    noAccounts:
      "No accounts yet. Add a bank with the integration and turn on transaction storage under Configure.",
    notEnabled:
      "Transactions are not stored for this bank. Turn on “Store transactions and reservations locally” under the bank's Configure.",
    noArchive: "No transactions fetched yet. They arrive with the next scheduled poll.",
    balance: "Balance",
    period: "Period",
    from: "From",
    to: "To",
    search: "Search text or amount",
    in: "In",
    out: "Out",
    net: "Net",
    opening: "Opening balance",
    closing: "Closing balance",
    reserved: "Reservations",
    date: "Date",
    text: "Text",
    amount: "Amount",
    runningBalance: "Balance",
    none: "No transactions in this period.",
    csv: "Download CSV",
    historyFrom: "History from",
    lastSync: "Last fetched",
    estimated: "The balance column is calculated from the current balance and the stored transactions.",
    error: "Could not load",
    noDate: "no date",
  },
  da: {
    title: "Kontoudtog",
    account: "Konto",
    noAccounts:
      "Ingen konti endnu. Tilføj en bank med integrationen og slå transaktioner til under Konfigurer.",
    notEnabled:
      "Der gemmes ikke posteringer for denne bank. Slå “Store transactions and reservations locally” til under bankens Konfigurer.",
    noArchive: "Ingen posteringer hentet endnu. De kommer ved næste planlagte opdatering.",
    balance: "Saldo",
    period: "Periode",
    from: "Fra",
    to: "Til",
    search: "Søg i tekst eller beløb",
    in: "Ind",
    out: "Ud",
    net: "Netto",
    opening: "Primosaldo",
    closing: "Ultimosaldo",
    reserved: "Reservationer",
    date: "Dato",
    text: "Tekst",
    amount: "Beløb",
    runningBalance: "Saldo",
    none: "Ingen posteringer i perioden.",
    csv: "Hent CSV",
    historyFrom: "Historik fra",
    lastSync: "Sidst hentet",
    estimated: "Saldokolonnen er beregnet ud fra den aktuelle saldo og de gemte posteringer.",
    error: "Kunne ikke hente",
    noDate: "uden dato",
  },
};

const STORAGE_KEY = "enablebanking-statement-account";

function iso(d) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function monthRange(year, month) {
  return [iso(new Date(year, month, 1)), iso(new Date(year, month + 1, 0))];
}

function escapeHtml(value) {
  return String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
}

class EnableBankingStatementPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    const now = new Date();
    [this._from, this._to] = monthRange(now.getFullYear(), now.getMonth());
    this._accounts = null;
    this._selected = null;
    this._statement = null;
    this._search = "";
    this._error = "";
    this._loading = false;
    this._started = false;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) {
      this._render();
      this._loadAccounts();
    } else if (this._menuButton) {
      this._menuButton.hass = hass;
    }
  }

  set narrow(value) {
    this._narrow = value;
    if (this._menuButton) this._menuButton.narrow = value;
  }

  set panel(value) {
    this._panel = value;
  }

  get _t() {
    const lang = (this._hass?.locale?.language || this._hass?.language || "en").slice(0, 2);
    return TEXT[lang] || TEXT.en;
  }

  get _locale() {
    return this._hass?.locale?.language || this._hass?.language || "en";
  }

  _money(value, currency) {
    if (value === null || value === undefined || value === "") return "";
    const number = Number(value);
    try {
      return new Intl.NumberFormat(this._locale, {
        style: currency ? "currency" : "decimal",
        currency: currency || undefined,
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }).format(number);
    } catch (_err) {
      return number.toFixed(2);
    }
  }

  _day(value, weekday = true) {
    if (!value) return this._t.noDate;
    const [y, m, d] = value.split("-").map(Number);
    const text = new Intl.DateTimeFormat(this._locale, {
      weekday: weekday ? "long" : undefined,
      day: "numeric",
      month: "long",
      year: "numeric",
    }).format(new Date(y, m - 1, d));
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  _monthLabel() {
    const [y, m, d] = this._from.split("-").map(Number);
    const [ty, tm, td] = this._to.split("-").map(Number);
    const start = new Date(y, m - 1, d);
    const end = new Date(ty, tm - 1, td);
    const [mf, mt] = monthRange(start.getFullYear(), start.getMonth());
    if (this._from === mf && this._to === mt) {
      return new Intl.DateTimeFormat(this._locale, { month: "long", year: "numeric" }).format(
        start,
      );
    }
    const f = new Intl.DateTimeFormat(this._locale, { dateStyle: "medium" });
    return `${f.format(start)} – ${f.format(end)}`;
  }

  async _loadAccounts() {
    try {
      const result = await this._hass.callWS({ type: "enablebanking/statement/accounts" });
      this._accounts = result.accounts;
      let saved = null;
      try {
        saved = window.localStorage.getItem(STORAGE_KEY);
      } catch (_err) {
        saved = null;
      }
      const usable = this._accounts.filter((a) => a.archived);
      this._selected =
        this._accounts.find((a) => `${a.entry_id}|${a.account_id}` === saved) ||
        usable[0] ||
        this._accounts[0] ||
        null;
      this._error = "";
    } catch (err) {
      this._error = `${this._t.error}: ${err.message || err}`;
      this._accounts = [];
    }
    this._render();
    this._loadStatement();
  }

  async _loadStatement() {
    const account = this._selected;
    this._statement = null;
    if (!account || !account.archived) {
      this._render();
      return;
    }
    this._loading = true;
    this._render();
    try {
      this._statement = await this._hass.callWS({
        type: "enablebanking/statement/transactions",
        entry_id: account.entry_id,
        account_id: account.account_id,
        date_from: this._from,
        date_to: this._to,
      });
      this._error = "";
    } catch (err) {
      this._error = `${this._t.error}: ${err.message || err}`;
    }
    this._loading = false;
    this._render();
  }

  _shiftMonth(delta) {
    const [y, m] = this._from.split("-").map(Number);
    [this._from, this._to] = monthRange(y, m - 1 + delta);
    this._loadStatement();
  }

  _matches(row) {
    const q = this._search.trim().toLowerCase();
    if (!q) return true;
    const haystack = `${row.counterparty} ${row.description} ${row.amount} ${this._money(row.amount)}`;
    return haystack.toLowerCase().includes(q.replace(",", ".")) || haystack.toLowerCase().includes(q);
  }

  _downloadCsv() {
    const s = this._statement;
    if (!s) return;
    const quote = (v) => {
      let text = String(v ?? "");
      if (/^[=+\-@\t\r]/.test(text) && !/^-?\d/.test(text)) text = `'${text}`;
      return `"${text.replace(/"/g, '""')}"`;
    };
    const lines = [["date", "counterparty", "description", "amount", "currency", "balance"]];
    for (const row of [...s.transactions].reverse()) {
      lines.push([row.date, row.counterparty, row.description, row.amount, row.currency, row.balance ?? ""]);
    }
    const csv = "﻿" + lines.map((l) => l.map(quote).join(";")).join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    const name = (this._selected?.name || "statement").replace(/[^\w.-]+/g, "_");
    a.href = url;
    a.download = `${name}_${this._from}_${this._to}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  _render() {
    if (!this._hass) return;
    const t = this._t;
    if (!this._started) {
      this._started = true;
      this.shadowRoot.innerHTML = `
        <style>${STYLE}</style>
        <div class="toolbar">
          <span class="menu"></span>
          <div class="title">${escapeHtml(t.title)}</div>
        </div>
        <div class="content"></div>`;
      const menu = document.createElement("ha-menu-button");
      menu.hass = this._hass;
      menu.narrow = this._narrow;
      this._menuButton = menu;
      this.shadowRoot.querySelector(".menu").appendChild(menu);
      this.shadowRoot.addEventListener("click", (ev) => this._onClick(ev));
      this.shadowRoot.addEventListener("change", (ev) => this._onChange(ev));
      this.shadowRoot.addEventListener("input", (ev) => this._onInput(ev));
    }
    this.shadowRoot.querySelector(".content").innerHTML = this._contentHtml();
    const search = this.shadowRoot.querySelector("#search");
    if (search && this._focusSearch) {
      search.focus();
      search.setSelectionRange(search.value.length, search.value.length);
      this._focusSearch = false;
    }
  }

  _contentHtml() {
    const t = this._t;
    if (this._accounts === null) return `<div class="card muted">…</div>`;
    if (!this._accounts.length) {
      return `${this._error ? `<div class="card error">${escapeHtml(this._error)}</div>` : ""}
        <div class="card muted">${escapeHtml(t.noAccounts)}</div>`;
    }
    const a = this._selected;
    const options = this._accounts
      .map((acc) => {
        const key = `${acc.entry_id}|${acc.account_id}`;
        const sel = a && key === `${a.entry_id}|${a.account_id}` ? " selected" : "";
        return `<option value="${escapeHtml(key)}"${sel}>${escapeHtml(acc.bank)} · ${escapeHtml(acc.name)}</option>`;
      })
      .join("");

    let body = "";
    if (!a.transactions_enabled && !a.archived) {
      body = `<div class="card muted">${escapeHtml(t.notEnabled)}</div>`;
    } else if (!a.archived) {
      body = `<div class="card muted">${escapeHtml(t.noArchive)}</div>`;
    } else {
      body = this._statementHtml(a);
    }

    return `
      <div class="card account">
        <label class="field">
          <span>${escapeHtml(t.account)}</span>
          <select id="account">${options}</select>
        </label>
        <div class="balance">
          <span class="label">${escapeHtml(t.balance)}</span>
          <span class="value">${escapeHtml(this._money(a.balance, a.currency))}</span>
        </div>
        <div class="meta">
          ${a.iban ? `<span>${escapeHtml(a.iban)}</span>` : ""}
          ${a.transactions_history_from ? `<span>${escapeHtml(t.historyFrom)} ${escapeHtml(this._day(a.transactions_history_from, false))}</span>` : ""}
        </div>
      </div>
      ${this._error ? `<div class="card error">${escapeHtml(this._error)}</div>` : ""}
      ${body}`;
  }

  _statementHtml(a) {
    const t = this._t;
    const s = this._statement;
    const period = `
      <div class="card period">
        <div class="nav">
          <button class="icon" data-action="prev" aria-label="previous">‹</button>
          <div class="month">${escapeHtml(this._monthLabel())}</div>
          <button class="icon" data-action="next" aria-label="next">›</button>
        </div>
        <div class="range">
          <label class="field small"><span>${escapeHtml(t.from)}</span>
            <input type="date" id="from" value="${this._from}" /></label>
          <label class="field small"><span>${escapeHtml(t.to)}</span>
            <input type="date" id="to" value="${this._to}" /></label>
        </div>
        <input type="search" id="search" placeholder="${escapeHtml(t.search)}" value="${escapeHtml(this._search)}" />
      </div>`;
    if (this._loading || !s) return `${period}<div class="card muted">…</div>`;

    const cur = a.currency;
    const summary = `
      <div class="card summary">
        <div><span class="label">${escapeHtml(t.in)}</span><span class="pos">${escapeHtml(this._money(s.total_in, cur))}</span></div>
        <div><span class="label">${escapeHtml(t.out)}</span><span class="neg">${escapeHtml(this._money(s.total_out, cur))}</span></div>
        <div><span class="label">${escapeHtml(t.net)}</span><span class="${Number(s.net) < 0 ? "neg" : "pos"}">${escapeHtml(this._money(s.net, cur))}</span></div>
        ${s.opening_balance !== null ? `<div><span class="label">${escapeHtml(t.opening)}</span><span>${escapeHtml(this._money(s.opening_balance, cur))}</span></div>` : ""}
        ${s.closing_balance !== null ? `<div><span class="label">${escapeHtml(t.closing)}</span><span>${escapeHtml(this._money(s.closing_balance, cur))}</span></div>` : ""}
      </div>`;

    const pending = s.pending.filter((r) => this._matches(r));
    const pendingHtml = pending.length
      ? `<div class="card list">
          <div class="list-title">${escapeHtml(t.reserved)}</div>
          ${pending.map((r) => this._rowHtml(r, cur, true)).join("")}
        </div>`
      : "";

    const rows = s.transactions.filter((r) => this._matches(r));
    let listHtml;
    if (!rows.length) {
      listHtml = `<div class="card muted">${escapeHtml(t.none)}</div>`;
    } else {
      const groups = [];
      for (const row of rows) {
        const last = groups[groups.length - 1];
        if (last && last.date === row.date) last.rows.push(row);
        else groups.push({ date: row.date, rows: [row] });
      }
      listHtml = `<div class="card list">
        ${groups
          .map(
            (g) => `<div class="day">${escapeHtml(this._day(g.date))}</div>
              ${g.rows.map((r) => this._rowHtml(r, cur, false)).join("")}`,
          )
          .join("")}
      </div>`;
    }

    return `${period}${summary}${pendingHtml}${listHtml}
      <div class="footer">
        <button class="text" data-action="csv">${escapeHtml(t.csv)}</button>
        <span class="muted small">${escapeHtml(t.estimated)}</span>
      </div>`;
  }

  _rowHtml(row, currency, pending) {
    const title = row.counterparty || row.description || "—";
    const sub = row.counterparty && row.description ? row.description : "";
    const amount = Number(row.amount);
    return `<div class="row${pending ? " pending" : ""}">
      <div class="desc">
        <div class="main">${escapeHtml(title)}</div>
        ${sub ? `<div class="sub">${escapeHtml(sub)}</div>` : ""}
        ${pending && row.date ? `<div class="sub">${escapeHtml(this._day(row.date, false))}</div>` : ""}
      </div>
      <div class="nums">
        <div class="${amount < 0 ? "neg" : "pos"}">${escapeHtml(this._money(row.amount, row.currency || currency))}</div>
        ${!pending && row.balance !== null && row.balance !== undefined ? `<div class="sub">${escapeHtml(this._money(row.balance, row.currency || currency))}</div>` : ""}
      </div>
    </div>`;
  }

  _onClick(ev) {
    const button = ev.target.closest("button[data-action]");
    if (!button) return;
    const action = button.dataset.action;
    if (action === "prev") this._shiftMonth(-1);
    else if (action === "next") this._shiftMonth(1);
    else if (action === "csv") this._downloadCsv();
  }

  _onChange(ev) {
    const id = ev.target.id;
    if (id === "account") {
      const [entry, account] = ev.target.value.split("|");
      this._selected = this._accounts.find((a) => a.entry_id === entry && a.account_id === account);
      try {
        window.localStorage.setItem(STORAGE_KEY, ev.target.value);
      } catch (_err) {
        // Remembering the account is only a convenience.
      }
      this._loadStatement();
    } else if ((id === "from" || id === "to") && ev.target.value) {
      if (id === "from") this._from = ev.target.value;
      else this._to = ev.target.value;
      if (this._from > this._to) {
        if (id === "from") this._to = this._from;
        else this._from = this._to;
      }
      this._loadStatement();
    }
  }

  _onInput(ev) {
    if (ev.target.id !== "search") return;
    this._search = ev.target.value;
    this._focusSearch = true;
    this._render();
  }
}

const STYLE = `
  :host {
    display: block;
    min-height: 100vh;
    background: var(--primary-background-color);
    color: var(--primary-text-color);
    font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif);
  }
  .toolbar {
    display: flex;
    align-items: center;
    height: var(--header-height, 56px);
    padding: 0 12px;
    background: var(--app-header-background-color, var(--primary-color));
    color: var(--app-header-text-color, var(--text-primary-color, #fff));
    position: sticky;
    top: 0;
    z-index: 2;
  }
  .title { font-size: 20px; margin-left: 8px; }
  .content {
    max-width: 760px;
    margin: 0 auto;
    padding: 16px;
    box-sizing: border-box;
  }
  .card {
    background: var(--card-background-color, #fff);
    border-radius: var(--ha-card-border-radius, 12px);
    box-shadow: var(--ha-card-box-shadow, none);
    border: 1px solid var(--divider-color, rgba(0,0,0,.12));
    padding: 16px;
    margin-bottom: 12px;
  }
  .muted { color: var(--secondary-text-color); }
  .error { color: var(--error-color, #db4437); }
  .small { font-size: 12px; }
  .field { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--secondary-text-color); }
  select, input {
    font: inherit;
    font-size: 15px;
    color: var(--primary-text-color);
    background: var(--secondary-background-color, #f5f5f5);
    border: 1px solid var(--divider-color, rgba(0,0,0,.12));
    border-radius: 8px;
    padding: 8px 10px;
    width: 100%;
    box-sizing: border-box;
  }
  .account .balance { display: flex; justify-content: space-between; align-items: baseline; margin-top: 14px; }
  .account .balance .value { font-size: 26px; font-weight: 500; }
  .label { color: var(--secondary-text-color); font-size: 13px; }
  .meta { display: flex; flex-wrap: wrap; gap: 4px 16px; margin-top: 6px; font-size: 12px; color: var(--secondary-text-color); }
  .period .nav { display: flex; align-items: center; justify-content: space-between; }
  .period .month { font-size: 17px; font-weight: 500; text-transform: capitalize; text-align: center; }
  .period .range { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin: 12px 0; }
  button.icon {
    font-size: 26px; line-height: 1; width: 40px; height: 40px; border-radius: 50%;
    border: none; background: transparent; color: var(--primary-color); cursor: pointer;
  }
  button.icon:hover { background: var(--secondary-background-color); }
  button.text {
    border: none; background: transparent; color: var(--primary-color);
    font: inherit; font-weight: 500; cursor: pointer; padding: 8px 0;
  }
  .summary { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 12px; }
  .summary > div { display: flex; flex-direction: column; gap: 2px; font-size: 16px; }
  .pos { color: var(--success-color, #43a047); }
  .neg { color: var(--primary-text-color); }
  .list { padding: 0; overflow: hidden; }
  .list-title, .day {
    padding: 10px 16px; font-size: 13px; font-weight: 500;
    color: var(--secondary-text-color);
    background: var(--secondary-background-color, #f5f5f5);
  }
  .row {
    display: flex; justify-content: space-between; gap: 12px;
    padding: 12px 16px; border-top: 1px solid var(--divider-color, rgba(0,0,0,.08));
  }
  .day + .row { border-top: none; }
  .row.pending { opacity: .8; }
  .desc { min-width: 0; }
  .main { overflow-wrap: anywhere; }
  .sub { font-size: 12px; color: var(--secondary-text-color); overflow-wrap: anywhere; }
  .nums { text-align: right; white-space: nowrap; }
  .footer { display: flex; flex-direction: column; gap: 4px; padding: 0 4px 24px; }
`;

customElements.define("enablebanking-statement-panel", EnableBankingStatementPanel);
