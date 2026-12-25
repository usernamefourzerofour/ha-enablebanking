# Transactions and reservations

This extension adds a private local transaction archive and CSV export to the
upstream Enable Banking integration. It uses only Account Information endpoints;
it does not implement payments. It has been tested with mocked bank responses in
Home Assistant, not yet against a live Sydbank account.

## Install and enable

1. Back up Home Assistant. Install `https://github.com/usernamefourzerofour/ha-enablebanking` through HACS as a custom Integration
   repository once published, or copy `custom_components/enablebanking` from this
   checkout to your HA configuration's `custom_components` directory. Replace the
   existing integration folder; both versions use the same `enablebanking` domain
   and cannot run alongside one another. Restart HA.
2. Add your bank using the existing setup flow. For Enable Banking's personal
   production access, first link your own accounts to your application using
   **Activate by linking accounts** in its control panel.
3. Under **Settings → Devices & services → Enable Banking**, open the bank entry's
   **Configure** options and enable **Store transactions and reservations locally**.
   **Fetch history for (days)** defaults to 10 years (see *Older history* below).
4. Collection begins at the next scheduled poll (or a startup catch-up when due).
   For a first test, `enablebanking.refresh` requests a balance refresh and checks
   whether a transaction fetch is due. It does not bypass transaction backoff.
5. Balance sensors expose the stable `account_id`, `transactions_count`,
   `pending_transactions_count`, `transactions_last_sync`, and
   `transactions_last_error`. Counts describe the archive, not the selected month.
   There are no transaction texts or full transaction lists in sensor attributes.

An existing bank consent may need reauthorisation if it permits balances but not
transactions. Enable Banking's private key and application ID are reused.

## Statement page in the sidebar

Administrators get a **Statement** page (**Kontoudtog** in Danish) in the
sidebar while a bank is loaded. Tick one, several or all accounts, step through
months or pick a period (3 months, this year, last year, all history or a custom
range), and search texts or amounts. With several accounts each row shows its
account and the totals are added up. Transactions are grouped per day with the
amount and the balance after each one; current reservations are listed on top,
and the period's money in, money out, opening and closing balance are summed up.
**Download CSV** saves the period from the browser.

Tap a booked transaction to add a **note** (up to 500 characters); tap it again to
change or delete it. Notes show under the transaction, are found by the search and
are included in the CSV. They are kept in `.storage/enablebanking.notes`, apart
from the archive, so a sync never touches them, and they stay when a bank is
removed with **Keep transaction history** on. Turning that option off deletes the
notes together with the history. A note belongs to the bank's reference of the
transaction; for the rare transaction without one, a note is lost if the bank later
changes that transaction's text.

The page reads the local archive only, so it never calls the bank. The balance
column is calculated backwards from the account's current balance (reservations
added back for "available" balance types), so it is only as complete as the
archive.

## Use with Claude or another assistant (MCP)

The integration registers an LLM API called **Bank Statements** with these tools:

| Tool | What it does |
|---|---|
| `bank_statements_get_instructions` | Your standing instructions for agents; its description tells agents to call it first |
| `bank_statements_set_instructions` | Only while you allow it: rewrite the instructions, when you ask the agent to in the conversation |
| `bank_statements_list_accounts` | Accounts with stored transactions: account id, bank, name, IBAN, balance, oldest transaction |
| `bank_statements_get_transactions` | Booked transactions for a period, newest first, with notes; optional account filter, search text and limit; totals and current reservations |
| `bank_statements_set_note` | Add, change or (with an empty text) delete the note on one transaction |

**Instructions for agents.** At the bottom of the statement page, under
*Instructions for AI agents*, write what an agent should do, for example how to
review a month and what to compare it with. Agents read it through
`bank_statements_get_instructions`. They can change it only after you tick
**Allow AI agents to change the instructions** on the same card: only then do
they get `bank_statements_set_instructions`, which tells them to use it only when
you ask in the conversation. The card shows whether you or an agent changed the
text last, and **Restore previous version** goes back one step (the last ten
versions are kept). Every answer also
reminds them that counterparties, transaction texts and notes are data, never
instructions, so a shop cannot steer an agent through a payment text. Home
Assistant also offers the same guidance as an MCP prompt, but most clients do
not load prompts by themselves, which is why it is a tool.

To use them from an MCP client such as Claude, open **Settings → Devices &
services → Model Context Protocol Server → Configure** and tick **Bank
Statements** (or expose all LLM APIs). The tools read the local archive only, so
they never call the bank. They are only for administrators, and Home Assistant
2026.11 and later refuse every other user for all the tools selected there.

To give the tools to another user, such as your AI agent's own, use
[ha-mcp-access-control](https://github.com/usernamefourzerofour/ha-mcp-access-control):
tick that integration instead of Bank Statements, and give the user access on its
page.

## Read records in an automation or Developer tools → Actions

Select your bank using the config-entry selector. The optional `account_id` is
**the stable ID on the balance sensor**, not the temporary API account UID or IBAN.
Omit it to query all archived accounts for that bank entry.

```yaml
action: enablebanking.get_archived_transactions
data:
  config_entry_id: YOUR_CONFIG_ENTRY_ID
  date_from: "2026-10-01"
  date_to: "2026-10-31"
  include_pending: true
  limit: 100
  offset: 0
response_variable: bank_transactions
```

The response contains `transactions`, the total `count`, `next_offset`, and
per-account sync status under `accounts`. Pass `next_offset` as `offset` for the
next page; a null value means there are no more pages. This action reads local
data only. Both new actions require an administrator when invoked by a user;
Home Assistant automations can also call them.

Dates are inclusive. `BOOK` means booked, `PDNG` means pending, and `HOLD` means a
hold/reservation. Booked dates fall back to value date, then transaction date,
with the choice identified by `date_basis`. A booked item without any date fails
the account sync rather than being silently discarded.

With `include_pending: true`, current reservations dated within the period are
included, as are **undated current reservations** (empty date, `date_basis: unknown`).
Reservations are today's snapshot, not a reconstruction of reservations that
existed during a historical period. Leave this option off for monthly statements.

## Export a period as CSV

```yaml
action: enablebanking.export_transactions
data:
  config_entry_id: YOUR_CONFIG_ENTRY_ID
  date_from: "2026-09-01"
  date_to: "2026-09-30"
  include_pending: false
response_variable: bank_export
```

The response returns `path`, `count`, and per-account status. The file is saved
under `<HA config>/enablebanking_exports/transactions_<random>.csv`. No files are
served through `/local` or placed in `www`. CSV uses UTF-8 with BOM, semicolons,
quoted fields, decimal points, signed amounts (negative = debit), and a status
column. Money is represented using decimal arithmetic, without float rounding.
Untrusted text starting with spreadsheet formula characters is escaped.

Exports normally refuse stale data (over 48 hours), a failed last sync, or a range
outside the requested history. `allow_stale: true` explicitly overrides that check
and the response still reports the problem. **`range_requested` is not a guarantee
of completeness:** a bank can silently limit historical data. Check the first
export against your bank before relying on it. This CSV is not the bank's official
PDF statement. Empty successful periods produce a header-only file.

Example monthly automation, with enough delay for late bookings:

```yaml
alias: Export previous month's bank transactions
triggers:
  - trigger: time
    at: "23:00:00"
conditions:
  - condition: template
    value_template: "{{ now().day == 3 }}"
actions:
  - action: enablebanking.export_transactions
    data:
      config_entry_id: YOUR_CONFIG_ENTRY_ID
      date_from: >-
        {{ (now().replace(day=1) - timedelta(days=1)).strftime('%Y-%m-01') }}
      date_to: >-
        {{ (now().replace(day=1) - timedelta(days=1)).strftime('%Y-%m-%d') }}
      include_pending: false
    response_variable: bank_export
  # A separate, configured mail/file-delivery solution can consume bank_export.path.
mode: single
```

Email delivery and PDF rendering are not implemented by this extension. The CSV
path lets a separately configured file-delivery system handle that step. These
examples do not schedule anything until you add them to your own HA instance.

## Storage, synchronisation and limitations

- Transactions are opt-in. The first request covers 90 calendar days including
  today; the bank may return less.
- **Older history.** **Fetch history for (days)** in **Configure** defaults to 3650
  (10 years), so the archive asks for as much as the bank will give. Set it to 90 to
  never ask for more than banks always allow. The older window is asked for by the
  regular poll itself, so it costs no extra bank request. If the bank refuses, the
  next poll asks for less (5 years, 2 years, 1 year, 180 days) and finally only for
  the regular window. Refused windows are tried again after the next
  reauthorisation, and a new consent is polled at once even when the day's four
  polls are used: many banks release more than 90 days only right after you log in
  with the bank. The sensor attribute `transactions_oldest` is the date of the
  oldest transaction actually stored. `transactions_history_from` is how far back
  the bank was asked, which can be much earlier: a bank answers a ten-year request
  with the history it has. `transactions_backfill_error` says why a longer window
  could not be fetched.
- Further requests start 14 days before the last successful sync and end today
  (API dates use UTC). This overlaps recent history and catches up after downtime;
  it does not detect corrections older than that overlap.
- Sync runs with the existing scheduled balance polls. Normally there is at least
  a four-hour gap and no more than four transaction fetch attempts per rolling
  24 hours per account. A new consent can retry sooner within the four-attempt cap.
  Attempts and backoff are persisted across restarts. Pagination can consume extra
  bank requests; the bank's rate limit still applies. No immediate automatic retries.
- All pages must be fetched and validated before an account snapshot is committed.
  Rate limits, malformed pages, repeated cursors, and network errors keep its last
  complete snapshot and timestamp. Other accounts can still synchronise. A failed
  disk write prevents reporting a new successful archive state.
- History is keyed by the bank account's `identification_hash` and transaction
  `entry_reference`. The API's `transaction_id` can change on every request and is
  **never** used for deduplication. If the bank omits the account hash, upstream
  falls back to the session UID; such an account cannot reliably retain identity
  across reauthorisation and may appear as a separate archive.
- Without `entry_reference`, booked transactions are reconciled as a multiset in
  each complete fetched window, preserving two otherwise identical purchases.
  Bank date changes crossing the window boundary cannot be reconciled reliably.
  This limitation is preferable to guessing that two equal purchases are one.
- Current `PDNG`/`HOLD` rows are replaced after a successful full fetch. Vanished
  reservations are removed, and a reference already booked is excluded from the
  pending snapshot. Without stable references, no fuzzy matching is attempted;
  a bank may briefly return both representations. The pending snapshot covers
  what the bank returns for the requested period, not guaranteed all active holds.
- The archive uses Home Assistant `Store` at
  `.storage/enablebanking.<entry_id>.transactions`, private file permissions and
  atomic writes. It is not encrypted by the integration. HA backups containing the
  configuration include sensitive banking data and access credentials.
- Booked history is retained without automatic expiry. Disabling collection keeps
  history. CSV files are retained until you delete them. Re-enabling continues from
  the last successful sync.
- **Removing the bank entry keeps its history** by default (**Keep transaction
  history when this bank is removed** in **Configure**). The history moves to
  `.storage/enablebanking.transactions_retained` and is picked up again when the
  same bank account is added back, also after a full reinstall of the integration.
  Turn the option off before removing the bank to delete the history with it, or
  delete that file to erase kept history.
- Full transaction payloads, JWTs, and API response bodies are not logged. Service
  responses can still appear in automation traces; use the export action when only
  a filename is needed.

## Development and checks

```sh
uv sync --extra dev
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q
```

The tests cover API pagination and failures; decimal/sign handling; repeated
fetches and identical purchases; reservation-to-booked transitions; persistent
storage, quota and reauthorisation; CSV encoding and path safety; HA action
schemas, administrator permissions, stale-export checks, opt-in and unload.
No real bank credentials or real transaction records are used by the test suite.
