// Bank Statements: a netbank-style statement page in the Home Assistant sidebar.
// Plain web component, no build step. Data comes from the admin-only websocket
// commands in statement.py, which read the local archive (no bank calls).

const TEXT = {
  en: {
    title: "Statement",
    tabStatement: "Statement",
    tabAi: "AI",
    aiInstructions: "Instructions",
    aiAccess: "Access",
    aiLoading: "Loading …",
    aiUnavailable: "The AI settings could not be loaded.",
    accounts: "Accounts",
    allAccounts: "All accounts",
    nAccounts: (n) => `${n} accounts`,
    noneSelected: "Select at least one account",
    noAccounts:
      "No accounts yet. Add a bank with the integration and turn on transaction storage under Configure.",
    notStored: "no transactions stored",
    balance: "Balance",
    totalBalance: "Total balance",
    from: "From",
    to: "To",
    search: "Search text or amount",
    in: "In",
    out: "Out",
    net: "Net",
    opening: "Opening balance",
    closing: "Closing balance",
    reserved: "Reservations",
    none: "No transactions in this period.",
    csv: "Download CSV",
    historyFrom: "Oldest transaction",
    estimated: "The balance after each transaction is calculated from the current balance and the stored transactions.",
    mixed: "The accounts use different currencies, so totals are not added up.",
    transfers: "Transfers between the selected accounts count both as money in and money out.",
    error: "Could not load",
    noDate: "no date",
    note: "Note",
    notePlaceholder: "Write a note for this transaction",
    save: "Save",
    cancel: "Cancel",
    remove: "Delete note",
    addNote: "Tap a transaction to add a note.",
    noteError: "Could not save the note",
    aiTitle: "Instructions for AI agents",
    aiHelp:
      "AI agents connected through Home Assistant's MCP server read this first (tool bank_statements_get_instructions). Describe what they should do, e.g. how to review a month and what to compare with. Agents can only change it if you allow it below.",
    aiPlaceholder:
      "E.g. When I ask for a monthly check: get last month's transactions from all accounts, compare with my budget, point out categories over budget, ignore transfers between my own accounts, and note 'checked' on large transactions you reviewed.",
    aiSaved: "Saved",
    aiUpdated: "Last changed",
    aiError: "Could not save the instructions",
    aiAllow: "Allow AI agents to change the instructions",
    aiAllowHelp:
      "When on, connected agents get a tool to rewrite these instructions, but only when you ask them to in the conversation.",
    aiUsers: "Users with access",
    aiUsersHelp:
      "Administrators can always use the tools. Choose the other users who can, such as your AI agent's own user. They cannot open this page.",
    aiNoUsers: "There are no other users. Add one under Settings → People.",
    aiByAgent: "changed by an AI agent",
    aiByUser: "changed by you",
    aiRestore: "Restore previous version",
    presets: {
      month: "Month",
      last3: "3 months",
      year: "This year",
      lastYear: "Last year",
      all: "All",
      custom: "Custom",
    },
  },
  da: {
    title: "Kontoudtog",
    tabStatement: "Kontoudtog",
    tabAi: "AI",
    aiInstructions: "Instrukser",
    aiAccess: "Adgang",
    aiLoading: "Henter …",
    aiUnavailable: "AI-indstillingerne kunne ikke hentes.",
    accounts: "Konti",
    allAccounts: "Alle konti",
    nAccounts: (n) => `${n} konti`,
    noneSelected: "Vælg mindst én konto",
    noAccounts:
      "Ingen konti endnu. Tilføj en bank med integrationen og slå transaktioner til under Konfigurer.",
    notStored: "ingen posteringer gemt",
    balance: "Saldo",
    totalBalance: "Samlet saldo",
    from: "Fra",
    to: "Til",
    search: "Søg i tekst eller beløb",
    in: "Ind",
    out: "Ud",
    net: "Netto",
    opening: "Primosaldo",
    closing: "Ultimosaldo",
    reserved: "Reservationer",
    none: "Ingen posteringer i perioden.",
    csv: "Hent CSV",
    historyFrom: "Ældste postering",
    estimated: "Saldoen efter hver postering er beregnet ud fra den aktuelle saldo og de gemte posteringer.",
    mixed: "Kontiene har forskellig valuta, så beløbene lægges ikke sammen.",
    transfers: "Overførsler mellem de valgte konti tæller både som ind og ud.",
    error: "Kunne ikke hente",
    noDate: "uden dato",
    note: "Note",
    notePlaceholder: "Skriv en note til posteringen",
    save: "Gem",
    cancel: "Annullér",
    remove: "Slet note",
    addNote: "Tryk på en postering for at tilføje en note.",
    noteError: "Kunne ikke gemme noten",
    aiTitle: "Instrukser til AI-agenter",
    aiHelp:
      "AI-agenter, der er koblet på via Home Assistants MCP-server, læser dette først (værktøjet bank_statements_get_instructions). Beskriv hvad de skal gøre, fx hvordan en måned gennemgås, og hvad der skal sammenholdes med. Agenterne kan kun ændre det, hvis du tillader det nedenfor.",
    aiPlaceholder:
      "Fx: Når jeg beder om et månedstjek: hent sidste måneds posteringer fra alle konti, sammenhold med mit budget, fremhæv kategorier over budget, ignorér overførsler mellem mine egne konti, og sæt noten 'tjekket' på store posteringer, du har gennemgået.",
    aiSaved: "Gemt",
    aiUpdated: "Sidst ændret",
    aiError: "Kunne ikke gemme instrukserne",
    aiAllow: "Tillad AI-agenter at ændre instrukserne",
    aiAllowHelp:
      "Når den er slået til, får tilkoblede agenter et værktøj til at omskrive instrukserne, men kun når du beder om det i samtalen.",
    aiUsers: "Brugere med adgang",
    aiUsersHelp:
      "Administratorer kan altid bruge værktøjerne. Vælg de andre brugere, der må, fx din AI-agents egen bruger. De kan ikke åbne denne side.",
    aiNoUsers: "Der er ingen andre brugere. Opret en under Indstillinger → Personer.",
    aiByAgent: "ændret af en AI-agent",
    aiByUser: "ændret af dig",
    aiRestore: "Gendan forrige version",
    presets: {
      month: "Måned",
      last3: "3 mdr.",
      year: "I år",
      lastYear: "Sidste år",
      all: "Alt",
      custom: "Egen periode",
    },
  },
};

const STORAGE_KEY = "enablebanking-statement-accounts";
const TAB_KEY = "enablebanking-statement-tab";
const PRESETS = ["month", "last3", "year", "lastYear", "all", "custom"];

function iso(d) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function monthRange(year, month) {
  return [iso(new Date(year, month, 1)), iso(new Date(year, month + 1, 0))];
}

function parseIso(value) {
  const [y, m, d] = value.split("-").map(Number);
  return new Date(y, m - 1, d);
}

function escapeHtml(value) {
  return String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
}

const keyOf = (a) => `${a.entry_id}|${a.account_id}`;

class EnableBankingStatementPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    const now = new Date();
    this._preset = "month";
    [this._from, this._to] = monthRange(now.getFullYear(), now.getMonth());
    this._accounts = null;
    this._selected = new Set();
    this._statement = null;
    this._search = "";
    this._error = "";
    this._loading = false;
    this._started = false;
    this._pickerOpen = false;
    this._request = 0;
    this._editing = null;
    this._draft = "";
    this._saving = false;
    this._ai = null; // { text, updated }
    this._aiDraft = "";
    this._aiOpen = false;
    this._aiFailed = false;
    try {
      this._tab = window.localStorage.getItem(TAB_KEY) === "ai" ? "ai" : "statement";
    } catch (_err) {
      this._tab = "statement";
    }
    this._aiStatus = "";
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

  get _usable() {
    return (this._accounts || []).filter((a) => a.archived);
  }

  get _chosen() {
    return this._usable.filter((a) => this._selected.has(keyOf(a)));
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
    const text = new Intl.DateTimeFormat(this._locale, {
      weekday: weekday ? "long" : undefined,
      day: "numeric",
      month: "long",
      year: "numeric",
    }).format(parseIso(value));
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  _periodLabel() {
    const start = parseIso(this._from);
    if (this._preset === "month") {
      const text = new Intl.DateTimeFormat(this._locale, { month: "long", year: "numeric" }).format(
        start,
      );
      return text.charAt(0).toUpperCase() + text.slice(1);
    }
    const f = new Intl.DateTimeFormat(this._locale, { dateStyle: "medium" });
    return `${f.format(start)} – ${f.format(parseIso(this._to))}`;
  }

  _applyPreset(preset) {
    const now = new Date();
    const y = now.getFullYear();
    const m = now.getMonth();
    this._preset = preset;
    if (preset === "month") [this._from, this._to] = monthRange(y, m);
    else if (preset === "last3") [this._from, this._to] = [monthRange(y, m - 2)[0], iso(now)];
    else if (preset === "year") [this._from, this._to] = [`${y}-01-01`, iso(now)];
    else if (preset === "lastYear") [this._from, this._to] = [`${y - 1}-01-01`, `${y - 1}-12-31`];
    else if (preset === "all") {
      const starts = this._chosen
        // Only real transactions count: how far back the bank was asked is not data.
        .map((a) => a.transactions_oldest)
        .filter(Boolean)
        .sort();
      this._from = starts[0] || monthRange(y, m - 2)[0];
      this._to = iso(now);
    }
    // "custom" keeps the current dates and shows the date fields.
    if (preset !== "custom") this._loadStatement();
    else this._render();
  }

  async _loadInstructions() {
    try {
      this._ai = await this._hass.callWS({ type: "enablebanking/statement/instructions" });
      this._aiDraft = this._ai.text || "";
      this._aiOpen = !this._ai.text ? false : this._aiOpen;
      this._aiFailed = false;
    } catch (_err) {
      this._ai = null;
      this._aiFailed = true;
    }
    this._render();
  }

  async _saveInstructions(extra = { text: this._aiDraft }) {
    this._aiStatus = "…";
    this._render();
    try {
      this._ai = await this._hass.callWS({
        type: "enablebanking/statement/instructions/set",
        ...extra,
      });
      this._aiDraft = this._ai.text;
      this._aiStatus = this._t.aiSaved;
    } catch (err) {
      this._aiStatus = `${this._t.aiError}: ${err.message || err}`;
    }
    this._render();
  }

  _aiTabHtml() {
    const t = this._t;
    if (!this._ai) {
      return `<div class="card muted">${escapeHtml(this._aiFailed ? t.aiUnavailable : t.aiLoading)}</div>`;
    }
    const changed = this._aiDraft.trim() !== (this._ai.text || "");
    const by = this._ai.updated_by === "agent" ? t.aiByAgent : t.aiByUser;
    const updated = this._ai.updated
      ? `${t.aiUpdated} ${new Intl.DateTimeFormat(this._locale, { dateStyle: "medium", timeStyle: "short" }).format(new Date(this._ai.updated))}, ${by}`
      : "";
    const agentChanged = this._ai.updated_by === "agent";
    const users =
      (this._ai.user_options || [])
        .map(
          (user) => `<label class="check ai-allow">
            <input type="checkbox" data-ai-user="${escapeHtml(user.id)}"${(this._ai.users || []).includes(user.id) ? " checked" : ""} />
            <span class="check-text"><span>${escapeHtml(user.name)}</span></span>
          </label>`
        )
        .join("") || `<p class="muted small">${escapeHtml(t.aiNoUsers)}</p>`;
    return `
      <div class="card ai">
        <h2 class="ai-heading">🤖 ${escapeHtml(t.aiTitle)}</h2>
        <p class="muted small">${escapeHtml(t.aiHelp)}</p>
        <textarea id="ai-draft" maxlength="10000" rows="14" placeholder="${escapeHtml(t.aiPlaceholder)}">${escapeHtml(this._aiDraft)}</textarea>
        <div class="editor-buttons">
          <span class="small${agentChanged && !this._aiStatus ? " warn" : " muted"}" id="ai-status">${escapeHtml(this._aiStatus || updated)}</span>
          <button class="filled" data-action="ai-save"${changed ? "" : " disabled"}>${escapeHtml(t.save)}</button>
        </div>
        ${this._ai.has_previous ? `<button class="text" data-action="ai-restore">${escapeHtml(t.aiRestore)}</button>` : ""}
      </div>
      <div class="card ai">
        <h2 class="ai-heading">${escapeHtml(t.aiAccess)}</h2>
        <label class="check ai-allow first">
          <input type="checkbox" id="ai-allow"${this._ai.allow_agent_edit ? " checked" : ""} />
          <span class="check-text">
            <span>${escapeHtml(t.aiAllow)}</span>
            <span class="sub">${escapeHtml(t.aiAllowHelp)}</span>
          </span>
        </label>
        <p class="ai-subheading"><b>${escapeHtml(t.aiUsers)}</b></p>
        <p class="muted small">${escapeHtml(t.aiUsersHelp)}</p>
        ${users}
      </div>`;
  }

  _tabsHtml() {
    const t = this._t;
    return [
      ["statement", t.tabStatement],
      ["ai", `🤖 ${t.tabAi}`],
    ]
      .map(
        ([id, label]) =>
          `<button class="tab${this._tab === id ? " active" : ""}" data-tab="${id}" role="tab" aria-selected="${this._tab === id}">${escapeHtml(label)}</button>`
      )
      .join("");
  }

  async _loadAccounts() {
    this._loadInstructions();
    try {
      const result = await this._hass.callWS({ type: "enablebanking/statement/accounts" });
      this._accounts = result.accounts;
      let saved = null;
      try {
        saved = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || "null");
      } catch (_err) {
        saved = null;
      }
      const usable = new Set(this._usable.map(keyOf));
      const restored = Array.isArray(saved) ? saved.filter((k) => usable.has(k)) : [];
      this._selected = new Set(restored.length ? restored : [...usable].slice(0, 1));
      this._error = "";
    } catch (err) {
      this._error = `${this._t.error}: ${err.message || err}`;
      this._accounts = [];
    }
    this._render();
    this._loadStatement();
  }

  _saveSelection() {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify([...this._selected]));
    } catch (_err) {
      // Remembering the selection is only a convenience.
    }
  }

  async _loadStatement() {
    const chosen = this._chosen;
    this._statement = null;
    this._editing = null;
    if (!chosen.length) {
      this._render();
      return;
    }
    this._loading = true;
    this._render();
    const request = ++this._request;
    try {
      const statement = await this._hass.callWS({
        type: "enablebanking/statement/transactions",
        accounts: chosen.map((a) => ({ entry_id: a.entry_id, account_id: a.account_id })),
        date_from: this._from,
        date_to: this._to,
      });
      if (request !== this._request) return; // a newer request superseded this one
      this._statement = statement;
      this._error = "";
    } catch (err) {
      if (request !== this._request) return;
      this._error = `${this._t.error}: ${err.message || err}`;
    }
    this._loading = false;
    this._render();
  }

  _shiftMonth(delta) {
    const start = parseIso(this._from);
    [this._from, this._to] = monthRange(start.getFullYear(), start.getMonth() + delta);
    this._loadStatement();
  }

  _matches(row) {
    const q = this._search.trim().toLowerCase();
    if (!q) return true;
    const text = `${row.counterparty} ${row.description} ${row.note || ""} ${row.account_name || ""} ${row.amount} ${this._money(row.amount)}`.toLowerCase();
    return text.includes(q) || text.includes(q.replace(",", "."));
  }

  _downloadCsv() {
    const s = this._statement;
    if (!s) return;
    const quote = (v) => {
      let text = String(v ?? "");
      if (/^[=+\-@\t\r]/.test(text) && !/^-?\d/.test(text)) text = `'${text}`;
      return `"${text.replace(/"/g, '""')}"`;
    };
    const lines = [["date", "account", "counterparty", "description", "amount", "currency", "balance", "note"]];
    for (const row of [...s.transactions].reverse()) {
      lines.push([
        row.date,
        row.account_name,
        row.counterparty,
        row.description,
        row.amount,
        row.currency,
        row.balance ?? "",
        row.note || "",
      ]);
    }
    const csv = "﻿" + lines.map((l) => l.map(quote).join(";")).join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    const chosen = this._chosen;
    const name = (chosen.length === 1 ? chosen[0].name : "accounts").replace(/[^\w.-]+/g, "_");
    a.href = url;
    a.download = `${name}_${this._from}_${this._to}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  _render() {
    if (!this._hass) return;
    if (!this._started) {
      this._started = true;
      this.shadowRoot.innerHTML = `
        <style>${STYLE}</style>
        <div class="toolbar">
          <span class="menu"></span>
          <div class="title">${escapeHtml(this._t.title)}</div>
        </div>
        <nav class="tabs" role="tablist"></nav>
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
    this.shadowRoot.querySelector(".tabs").innerHTML = this._tabsHtml();
    // Keep the cursor in the AI text when something re-renders while typing.
    const active = this.shadowRoot.activeElement;
    const keep = active?.id === "ai-draft" ? [active.selectionStart, active.selectionEnd] : null;
    this.shadowRoot.querySelector(".content").innerHTML = this._contentHtml();
    if (keep) {
      const ai = this.shadowRoot.querySelector("#ai-draft");
      if (ai) {
        ai.focus();
        ai.setSelectionRange(...keep);
      }
    }
    const draft = this.shadowRoot.querySelector("#note-draft");
    if (draft && this._focusNote) {
      draft.focus();
      draft.setSelectionRange(draft.value.length, draft.value.length);
      this._focusNote = false;
    }
    const search = this.shadowRoot.querySelector("#search");
    if (search && this._focusSearch) {
      search.focus();
      search.setSelectionRange(search.value.length, search.value.length);
      this._focusSearch = false;
    }
  }

  _contentHtml() {
    const t = this._t;
    if (this._tab === "ai") return this._aiTabHtml();
    if (this._accounts === null) return `<div class="card muted">…</div>`;
    const error = this._error ? `<div class="card error">${escapeHtml(this._error)}</div>` : "";
    if (!this._usable.length) {
      return `${error}<div class="card muted">${escapeHtml(t.noAccounts)}</div>`;
    }
    const chosen = this._chosen;
    return `${this._accountsHtml(chosen)}${error}${
      chosen.length ? this._statementHtml(chosen) : `<div class="card muted">${escapeHtml(t.noneSelected)}</div>`
    }`;
  }

  _accountsHtml(chosen) {
    const t = this._t;
    const usable = this._usable;
    const all = chosen.length === usable.length;
    const label = !chosen.length
      ? t.noneSelected
      : all && usable.length > 1
        ? t.allAccounts
        : chosen.length === 1
          ? `${chosen[0].bank} · ${chosen[0].name}`
          : t.nAccounts(chosen.length);

    const items = (this._accounts || [])
      .map((a) => {
        const key = keyOf(a);
        const disabled = !a.archived;
        return `<label class="check${disabled ? " disabled" : ""}">
          <input type="checkbox" data-account="${escapeHtml(key)}"${this._selected.has(key) ? " checked" : ""}${disabled ? " disabled" : ""} />
          <span class="check-text">
            <span>${escapeHtml(a.name)}</span>
            <span class="sub">${escapeHtml(a.bank)}${disabled ? ` · ${escapeHtml(t.notStored)}` : ""}</span>
          </span>
          <span class="check-amount">${escapeHtml(this._money(a.balance, a.currency))}</span>
        </label>`;
      })
      .join("");

    const currencies = new Set(chosen.map((a) => a.currency));
    const known = chosen.every((a) => a.balance !== null && a.balance !== undefined);
    const total =
      chosen.length && currencies.size === 1 && known
        ? this._money(
            chosen.reduce((sum, a) => sum + Number(a.balance), 0),
            chosen[0].currency,
          )
        : "";
    const single = chosen.length === 1 ? chosen[0] : null;

    return `
      <div class="card account">
        <div class="field-label">${escapeHtml(t.accounts)}</div>
        <details class="picker"${this._pickerOpen ? " open" : ""}>
          <summary>${escapeHtml(label)}</summary>
          <div class="options">
            ${
              usable.length > 1
                ? `<label class="check all">
                    <input type="checkbox" data-account="__all__"${all ? " checked" : ""} />
                    <span class="check-text"><span>${escapeHtml(t.allAccounts)}</span></span>
                  </label>`
                : ""
            }
            ${items}
          </div>
        </details>
        ${
          total
            ? `<div class="balance">
                <span class="label">${escapeHtml(single ? t.balance : t.totalBalance)}</span>
                <span class="value">${escapeHtml(total)}</span>
              </div>`
            : ""
        }
        ${
          single
            ? `<div class="meta">
                ${single.iban ? `<span>${escapeHtml(single.iban)}</span>` : ""}
                ${single.transactions_oldest ? `<span>${escapeHtml(t.historyFrom)} ${escapeHtml(this._day(single.transactions_oldest, false))}</span>` : ""}
              </div>`
            : ""
        }
      </div>`;
  }

  _periodHtml() {
    const t = this._t;
    const chips = PRESETS.map(
      (p) =>
        `<button class="chip${this._preset === p ? " active" : ""}" data-preset="${p}">${escapeHtml(t.presets[p])}</button>`,
    ).join("");
    const nav =
      this._preset === "month"
        ? `<div class="nav">
            <button class="icon" data-action="prev" aria-label="previous">‹</button>
            <div class="period-label">${escapeHtml(this._periodLabel())}</div>
            <button class="icon" data-action="next" aria-label="next">›</button>
          </div>`
        : `<div class="nav"><div class="period-label">${escapeHtml(this._periodLabel())}</div></div>`;
    const custom =
      this._preset === "custom"
        ? `<div class="range">
            <label><span class="field-label">${escapeHtml(t.from)}</span>
              <input type="date" id="from" value="${this._from}" max="${this._to}" /></label>
            <label><span class="field-label">${escapeHtml(t.to)}</span>
              <input type="date" id="to" value="${this._to}" min="${this._from}" /></label>
          </div>`
        : "";
    return `
      <div class="card period">
        <div class="chips">${chips}</div>
        ${nav}
        ${custom}
        <input type="search" id="search" placeholder="${escapeHtml(t.search)}" value="${escapeHtml(this._search)}" />
      </div>`;
  }

  _statementHtml(chosen) {
    const t = this._t;
    const s = this._statement;
    const period = this._periodHtml();
    if (this._loading || !s) return `${period}<div class="card muted">…</div>`;

    const multi = chosen.length > 1;
    const cur = s.mixed_currency ? "" : s.currency;
    const show = (value) => (s.mixed_currency ? "–" : this._money(value, cur));
    const summary = `
      <div class="card summary">
        <div><span class="label">${escapeHtml(t.in)}</span><span class="pos">${escapeHtml(show(s.total_in))}</span></div>
        <div><span class="label">${escapeHtml(t.out)}</span><span>${escapeHtml(show(s.total_out))}</span></div>
        <div><span class="label">${escapeHtml(t.net)}</span><span class="${Number(s.net) < 0 ? "" : "pos"}">${escapeHtml(show(s.net))}</span></div>
        ${s.opening_balance !== null && !s.mixed_currency ? `<div><span class="label">${escapeHtml(t.opening)}</span><span>${escapeHtml(this._money(s.opening_balance, cur))}</span></div>` : ""}
        ${s.closing_balance !== null && !s.mixed_currency ? `<div><span class="label">${escapeHtml(t.closing)}</span><span>${escapeHtml(this._money(s.closing_balance, cur))}</span></div>` : ""}
      </div>`;

    const pending = s.pending.filter((r) => this._matches(r));
    const pendingHtml = pending.length
      ? `<div class="card list">
          <div class="list-title">${escapeHtml(t.reserved)}</div>
          ${pending.map((r) => this._rowHtml(r, true, multi)).join("")}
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
              ${g.rows.map((r) => this._rowHtml(r, false, multi)).join("")}`,
          )
          .join("")}
      </div>`;
    }

    const notes = [t.addNote, multi ? t.transfers : t.estimated];
    if (s.mixed_currency) notes.push(t.mixed);
    return `${period}${summary}${pendingHtml}${listHtml}
      <div class="footer">
        <button class="text" data-action="csv">${escapeHtml(t.csv)}</button>
        ${notes.map((n) => `<span class="muted small">${escapeHtml(n)}</span>`).join("")}
      </div>`;
  }

  _rowKey(row) {
    return row.record_id ? `${row.account_key}|${row.record_id}` : null;
  }

  _rowHtml(row, pending, multi) {
    const t = this._t;
    const title = row.counterparty || row.description || "—";
    const subs = [];
    if (row.counterparty && row.description) subs.push(row.description);
    if (multi && row.account_name) subs.push(row.account_name);
    if (pending && row.date) subs.push(this._day(row.date, false));
    const amount = Number(row.amount);
    const showBalance = !pending && row.balance !== null && row.balance !== undefined;
    const key = pending ? null : this._rowKey(row);
    const editing = key && key === this._editing;
    const note =
      !editing && row.note ? `<div class="note">📝 ${escapeHtml(row.note)}</div>` : "";
    const editor = editing
      ? `<div class="editor">
          <textarea id="note-draft" maxlength="500" rows="3" placeholder="${escapeHtml(t.notePlaceholder)}">${escapeHtml(this._draft)}</textarea>
          <div class="editor-buttons">
            ${row.note ? `<button class="text danger" data-action="note-delete"${this._saving ? " disabled" : ""}>${escapeHtml(t.remove)}</button>` : "<span></span>"}
            <span>
              <button class="text" data-action="note-cancel">${escapeHtml(t.cancel)}</button>
              <button class="filled" data-action="note-save"${this._saving ? " disabled" : ""}>${escapeHtml(t.save)}</button>
            </span>
          </div>
        </div>`
      : "";
    return `<div class="row${pending ? " pending" : ""}${key ? " editable" : ""}${editing ? " editing" : ""}"${key && !editing ? ` data-edit="${escapeHtml(key)}"` : ""}>
      <div class="line">
        <div class="desc">
          <div class="main">${escapeHtml(title)}</div>
          ${subs.map((s) => `<div class="sub">${escapeHtml(s)}</div>`).join("")}
          ${note}
        </div>
        <div class="nums">
          <div class="${amount < 0 ? "" : "pos"}">${escapeHtml(this._money(row.amount, row.currency))}</div>
          ${showBalance ? `<div class="sub">${escapeHtml(this._money(row.balance, row.currency))}</div>` : ""}
        </div>
      </div>
      ${editor}
    </div>`;
  }

  _findRow(key) {
    return (this._statement?.transactions || []).find((r) => this._rowKey(r) === key);
  }

  _startEdit(key) {
    const row = this._findRow(key);
    if (!row) return;
    this._editing = key;
    this._draft = row.note || "";
    this._focusNote = true;
    this._render();
  }

  async _saveNote(text) {
    const row = this._findRow(this._editing);
    if (!row || this._saving) return;
    const [, accountId] = row.account_key.split("|");
    this._saving = true;
    this._render();
    try {
      const result = await this._hass.callWS({
        type: "enablebanking/statement/note",
        account_id: accountId,
        record_id: row.record_id,
        note: text,
      });
      row.note = result.note;
      this._editing = null;
      this._error = "";
    } catch (err) {
      this._error = `${this._t.noteError}: ${err.message || err}`;
    }
    this._saving = false;
    this._render();
  }

  _onClick(ev) {
    const tab = ev.target.closest("[data-tab]");
    if (tab) {
      this._tab = tab.dataset.tab;
      try {
        window.localStorage.setItem(TAB_KEY, this._tab);
      } catch (_err) {
        // Remembering the tab is only a convenience.
      }
      this._render();
      return;
    }
    const summary = ev.target.closest("summary");
    if (summary) {
      // Track open/closed ourselves; re-rendering would otherwise reset it.
      ev.preventDefault();
      if (summary.classList.contains("ai-summary")) this._aiOpen = !this._aiOpen;
      else this._pickerOpen = !this._pickerOpen;
      this._render();
      return;
    }
    const chip = ev.target.closest("button[data-preset]");
    if (chip) {
      this._applyPreset(chip.dataset.preset);
      return;
    }
    const button = ev.target.closest("button[data-action]");
    if (!button) {
      const editable = ev.target.closest("[data-edit]");
      if (editable && !ev.target.closest(".editor")) this._startEdit(editable.dataset.edit);
      return;
    }
    const action = button.dataset.action;
    if (action === "note-save") return this._saveNote(this._draft);
    if (action === "note-delete") return this._saveNote("");
    if (action === "ai-save") return this._saveInstructions();
    if (action === "ai-restore") return this._saveInstructions({ restore_previous: true });
    if (action === "note-cancel") {
      this._editing = null;
      this._render();
      return;
    }
    if (action === "prev") this._shiftMonth(-1);
    else if (action === "next") this._shiftMonth(1);
    else if (action === "csv") this._downloadCsv();
  }

  _onChange(ev) {
    const target = ev.target;
    if (target.id === "ai-allow") {
      this._saveInstructions({ allow_agent_edit: target.checked });
      return;
    }
    if (target.dataset && target.dataset.aiUser) {
      const boxes = [...this.shadowRoot.querySelectorAll("[data-ai-user]")];
      this._saveInstructions({
        users: boxes.filter((box) => box.checked).map((box) => box.dataset.aiUser),
      });
      return;
    }
    if (target.dataset && target.dataset.account) {
      const key = target.dataset.account;
      if (key === "__all__") {
        this._selected = new Set(target.checked ? this._usable.map(keyOf) : []);
      } else if (target.checked) {
        this._selected.add(key);
      } else {
        this._selected.delete(key);
      }
      this._saveSelection();
      if (this._preset === "all") this._applyPreset("all");
      else this._loadStatement();
      return;
    }
    if ((target.id === "from" || target.id === "to") && target.value) {
      if (target.id === "from") this._from = target.value;
      else this._to = target.value;
      if (this._from > this._to) {
        if (target.id === "from") this._to = this._from;
        else this._from = this._to;
      }
      this._loadStatement();
    }
  }

  _onInput(ev) {
    if (ev.target.id === "ai-draft") {
      // No re-render while typing; just enable the save button and clear the status.
      this._aiDraft = ev.target.value;
      const button = this.shadowRoot.querySelector('button[data-action="ai-save"]');
      if (button) button.disabled = this._aiDraft.trim() === (this._ai?.text || "");
      return;
    }
    if (ev.target.id === "note-draft") {
      this._draft = ev.target.value; // no re-render: keep the cursor where it is
      return;
    }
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
    -webkit-text-size-adjust: 100%;
  }
  * { box-sizing: border-box; }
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
  .content { max-width: 760px; margin: 0 auto; padding: 16px; }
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
  .field-label { display: block; font-size: 13px; color: var(--secondary-text-color); margin-bottom: 6px; }
  .label { color: var(--secondary-text-color); font-size: 13px; }

  .picker summary {
    list-style: none;
    cursor: pointer;
    padding: 10px 36px 10px 12px;
    border-radius: 10px;
    background: var(--secondary-background-color, #f2f2f2);
    border: 1px solid var(--divider-color, rgba(0,0,0,.12));
    font-size: 15px;
    position: relative;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .picker summary::-webkit-details-marker { display: none; }
  .picker summary::after {
    content: "";
    position: absolute;
    right: 14px;
    top: 50%;
    width: 8px;
    height: 8px;
    border-right: 2px solid var(--secondary-text-color);
    border-bottom: 2px solid var(--secondary-text-color);
    transform: translateY(-70%) rotate(45deg);
  }
  .picker[open] summary::after { transform: translateY(-30%) rotate(-135deg); }
  .options {
    margin-top: 8px;
    border: 1px solid var(--divider-color, rgba(0,0,0,.12));
    border-radius: 10px;
    overflow: hidden;
  }
  .check {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 10px 12px;
    border-top: 1px solid var(--divider-color, rgba(0,0,0,.08));
    cursor: pointer;
  }
  .check:first-child { border-top: none; }
  .check.all { background: var(--secondary-background-color, #f5f5f5); font-weight: 500; }
  .check.disabled { opacity: .5; cursor: default; }
  .check input { width: 20px; height: 20px; margin: 0; accent-color: var(--primary-color); flex: none; }
  .check-text { display: flex; flex-direction: column; min-width: 0; flex: 1; }
  .check-amount { white-space: nowrap; font-size: 14px; }

  .account .balance { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; margin-top: 14px; }
  .account .balance .value { font-size: 26px; font-weight: 500; text-align: right; }
  .meta { display: flex; flex-wrap: wrap; gap: 4px 16px; margin-top: 6px; font-size: 12px; color: var(--secondary-text-color); }

  .chips { display: flex; flex-wrap: wrap; gap: 8px; }
  .chip {
    flex: none;
    border: 1px solid var(--divider-color, rgba(0,0,0,.2));
    background: transparent;
    color: var(--primary-text-color);
    border-radius: 18px;
    padding: 7px 14px;
    font: inherit;
    font-size: 14px;
    cursor: pointer;
  }
  .chip.active {
    background: var(--primary-color);
    border-color: var(--primary-color);
    color: var(--text-primary-color, #fff);
  }
  .nav { display: flex; align-items: center; justify-content: space-between; min-height: 44px; margin: 8px 0; }
  .period-label { flex: 1; text-align: center; font-size: 17px; font-weight: 500; }
  button.icon {
    font-size: 26px; line-height: 1; width: 44px; height: 44px; border-radius: 50%;
    border: none; background: transparent; color: var(--primary-color); cursor: pointer; flex: none;
  }
  button.icon:hover { background: var(--secondary-background-color); }
  .range { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 10px; margin-bottom: 12px; }
  .range label { display: block; min-width: 0; }
  input[type="date"], input[type="search"] {
    -webkit-appearance: none;
    appearance: none;
    display: block;
    width: 100%;
    min-width: 0;
    max-width: 100%;
    height: 44px;
    font: inherit;
    font-size: 16px;
    text-align: left;
    color: var(--primary-text-color);
    background: var(--secondary-background-color, #f2f2f2);
    border: 1px solid var(--divider-color, rgba(0,0,0,.12));
    border-radius: 10px;
    padding: 0 12px;
  }
  input[type="date"]::-webkit-date-and-time-value { text-align: left; }
  button.text {
    border: none; background: transparent; color: var(--primary-color);
    font: inherit; font-weight: 500; cursor: pointer; padding: 8px 0; align-self: flex-start;
  }

  .summary { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 12px; }
  .summary > div { display: flex; flex-direction: column; gap: 2px; font-size: 16px; }
  .pos { color: var(--success-color, #43a047); }
  .list { padding: 0; overflow: hidden; }
  .list-title, .day {
    padding: 10px 16px; font-size: 13px; font-weight: 500;
    color: var(--secondary-text-color);
    background: var(--secondary-background-color, #f5f5f5);
  }
  .row { padding: 12px 16px; border-top: 1px solid var(--divider-color, rgba(0,0,0,.08)); }
  .row .line { display: flex; justify-content: space-between; gap: 12px; }
  .row.editable { cursor: pointer; }
  .row.editable:hover { background: var(--secondary-background-color, #f7f7f7); }
  .row.editing { cursor: default; background: var(--secondary-background-color, #f7f7f7); }
  .note {
    margin-top: 4px; font-size: 13px; font-style: italic;
    color: var(--primary-text-color); overflow-wrap: anywhere; white-space: pre-wrap;
  }
  .editor { margin-top: 10px; }
  .editor textarea {
    display: block; width: 100%; min-height: 72px; resize: vertical;
    font: inherit; font-size: 16px; padding: 10px 12px;
    color: var(--primary-text-color);
    background: var(--card-background-color, #fff);
    border: 1px solid var(--divider-color, rgba(0,0,0,.2)); border-radius: 10px;
  }
  .editor-buttons { display: flex; justify-content: space-between; align-items: center; margin-top: 8px; gap: 8px; }
  .editor-buttons > span { display: flex; gap: 8px; align-items: center; }
  button.filled {
    border: none; border-radius: 18px; padding: 8px 18px; font: inherit; font-weight: 500;
    background: var(--primary-color); color: var(--text-primary-color, #fff); cursor: pointer;
  }
  button:disabled { opacity: .5; cursor: default; }
  button.text.danger { color: var(--error-color, #db4437); }
  .warn { color: var(--warning-color, #f57c00); }
  .ai-allow { margin-top: 12px; border-top: 1px solid var(--divider-color, rgba(0,0,0,.08)); padding: 12px 0 0; }
  .tabs {
    display: flex; gap: 4px; padding: 8px 12px;
    background: var(--card-background-color, #fff);
    border-bottom: 1px solid var(--divider-color, rgba(0,0,0,.12));
    position: sticky; top: var(--header-height, 56px); z-index: 1;
  }
  .tab {
    border: none; background: transparent; color: var(--primary-text-color);
    font: inherit; font-size: 15px; padding: 8px 16px; border-radius: 18px; cursor: pointer;
  }
  .tab.active { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .ai-heading { font-size: 18px; font-weight: 500; margin: 0 0 8px; }
  .ai-subheading { margin: 16px 0 4px; }
  .ai-allow.first { margin-top: 0; padding-top: 0; border-top: none; }
  .ai-summary { cursor: pointer; font-weight: 500; font-size: 15px; list-style: none; }
  .ai-summary::-webkit-details-marker { display: none; }
  .ai textarea {
    display: block; width: 100%; min-height: 160px; resize: vertical;
    font: inherit; font-size: 16px; padding: 10px 12px;
    color: var(--primary-text-color);
    background: var(--secondary-background-color, #f2f2f2);
    border: 1px solid var(--divider-color, rgba(0,0,0,.2)); border-radius: 10px;
  }
  .day + .row, .list-title + .row { border-top: none; }
  .row.pending { opacity: .8; }
  .desc { min-width: 0; }
  .main { overflow-wrap: anywhere; }
  .sub { font-size: 12px; color: var(--secondary-text-color); overflow-wrap: anywhere; }
  .nums { text-align: right; white-space: nowrap; }
  .footer { display: flex; flex-direction: column; gap: 6px; padding: 0 4px 24px; }
`;

customElements.define("enablebanking-statement-panel", EnableBankingStatementPanel);
