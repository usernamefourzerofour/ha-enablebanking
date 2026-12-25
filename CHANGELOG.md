# Changelog

Releases up to and including 0.6.11 are described in the
[GitHub release notes](https://github.com/SurfHost/ha-enablebanking/releases).

## [0.13.0b5] - 2026-12-25

### Changed
- The switch **Allow AI agents to change the instructions** is gone, and `bank_statements_set_instructions` is always among the tools. Choose who gets it in ha-mcp-access-control: a user with *Read only* does not, and neither does one whose tools you ticked one by one without it. **If the switch was off, check this before you update.** An administrator who connects an agent directly gets the tool; the MCP server's *Read-only* option leaves it out.

## [0.13.0b4] - 2026-12-25

### Changed
- **The MCP tools are only for administrators again.** The list of users on the Statement page is gone. To give the tools to another user, such as your AI agent's own, use [ha-mcp-access-control](https://github.com/usernamefourzerofour/ha-mcp-access-control): select it instead of Bank Statements in the options of the MCP server, and give the user access on its page **before you update**. Users you had chosen lose access otherwise.
- If Bank Statements is selected directly in the MCP server or in a conversation agent, Home Assistant refuses every user who is not an administrator, also for the other tools selected there. Requests without a user, such as those from a voice satellite, are refused too.

## [0.13.0b3] - 2026-12-25

### Security
- **`enablebanking.get_transactions` now requires an administrator**, like `get_archived_transactions` and `export_transactions`. Before, every Home Assistant user could fetch transactions with it. Automations still work. A script or dashboard button that a user without administrator rights starts is refused.

## [0.13.0b2] - 2026-12-23

### Added
- Choose which users besides administrators may use the MCP tools, under **Instructions for AI agents** on the Statement page. No one is chosen by default. The page and the actions still require an administrator.

## [0.13.0b1] - 2026-12-22

Merges upstream Enable Banking 0.8.0 (see its entry below): errors and a repair issue per account, `last_success_at`, masked account names and quieter logs.

### Changed
- `last_error` on a balance sensor is now per account. A bank-wide problem (for example an expired consent) still shows when the account has no error of its own.
- Bank error responses stay out of exception messages and logs, as before in this fork; upstream includes the first 200 characters.

## [0.12.0b3] - 2026-12-17

### Changed
- **Instructions for AI agents can be up to 10,000 characters** (was 4,000).

## [0.12.0b2] - 2026-12-16

### Added
- **Agents can change the instructions, if you allow it.** A new switch on the instructions card, off by default, gives agents the tool `bank_statements_set_instructions`; the tool says to use it only when the user asks in the conversation. The card shows whether you or an agent changed the text last and can restore the previous version; the last ten versions are kept.

## [0.12.0b1] - 2026-12-16

### Added
- **Standing instructions for AI agents.** Write them under *Instructions for AI agents* at the bottom of the statement page. The new tool `bank_statements_get_instructions` hands them to agents and tells them to call it first; agents cannot change them. All Bank Statements tool output is framed so that counterparties, transaction texts and notes count as data, never instructions. Admin-only websocket commands `enablebanking/statement/instructions` and `enablebanking/statement/instructions/set`; stored in `.storage/enablebanking.agent_instructions`.

## [0.11.0b3] - 2026-12-13

### Added
- **Re-authorisation is hard to miss.** When the bank rejects the consent, a persistent notification names the bank and includes the bank login link (refreshed about every 50 minutes, because the link expires after an hour). A repair under Settings → System → Repairs stays until a poll succeeds and opens the re-authentication flow. The same repair warns from 14 days before the agreed end date.
- **Consent status.** Balance sensors and a Consent sensor report `ok`, `expiring`, `expired` or `revoked`. After the bank rejects the session, the old agreed end date is no longer shown as `consent_expires_at`.
- **Refresh balances button** on the bank device. It runs the same poll as `enablebanking.refresh`, for that bank only.

### Changed
- **Re-authentication opens on the bank link** when the private key and application ID are already stored, with numbered steps: open the link, log in (MitID for Danish banks), copy the `code`, paste it.
- **A successful re-authentication polls immediately**, and so does setup when cached balances are already stale, unless every account is still inside a PSD2 back-off.

## [0.11.0b2] - 2026-12-12

### Fixed
- **LLM tools return `llm.ToolResult`.** Home Assistant 2026.12 logs a deprecation when a tool returns a plain JSON object, and that stops working in 2027.11. `bank_statements_list_accounts`, `bank_statements_get_transactions` and `bank_statements_set_note` now return a `ToolResult`. The JSON in `data` is the same object the model received before, and failures are still `HomeAssistantError`. The minimum Home Assistant version stays 2026.4.0: `ToolResult` arrived in 2026.10, with `ToolAnnotations` and the tool `integration` attribute these tools already use.

## [0.11.0b1] - 2026-12-12

### Added
- **"Bank Statements" LLM API for MCP and Assist** with the tools `bank_statements_list_accounts`, `bank_statements_get_transactions` (with notes, search and totals) and `bank_statements_set_note`. Select it in the Model Context Protocol Server integration's options. Admin only; reads the local archive, no bank calls.

## [0.10.0b1] - 2026-12-12

### Added
- **Notes on transactions.** Tap a booked transaction on the statement page to add, change or delete a note. Notes are searchable, included in the CSV download, kept in their own store (`.storage/enablebanking.notes`) and survive syncs and a removed and re-added bank. Admin-only websocket command `enablebanking/statement/note`.

## [0.9.0b6] - 2026-12-07

### Fixed
- **False "Authentication expired" after a refused transaction fetch.** A bank refusing transactions for one account, a long history window, or a used-up daily allowance with 401/403/404 was taken as an expired consent and asked for MitID again, although the balances had just been fetched with that consent. It is now recorded on that account (`access_denied`, or `history_refused` with a shorter window next time) and the other accounts continue. Only the balance poll starts a reauthorisation.

## [0.9.0b5] - 2026-11-30

### Fixed
- **"All" still started ten years back with several accounts selected** when one of them had no stored transaction: it fell back to the requested start. It now uses only real transactions.

## [0.9.0b4] - 2026-11-30

### Fixed
- **The statement page showed how far back the bank was asked, not how far the history goes.** After a ten-year request it read "History from" ten years ago even when the bank only had a few years. It now shows the oldest stored transaction, from the new sensor attribute `transactions_oldest`, and "All" starts there.

## [0.9.0b3] - 2026-11-29

### Added
- **Several or all accounts on the statement page.** Tick accounts in a list (or "All accounts"); rows show which account they belong to, and in, out, net, opening and closing balance are added up. The running balance per row is shown for a single account only.
- **Period shortcuts**: month (with arrows), 3 months, this year, last year, all history and a custom period.

### Changed
- The date fields only appear for a custom period and no longer overflow on iPhone.
- The `enablebanking/statement/transactions` websocket command takes an `accounts` list instead of `entry_id` and `account_id`.

## [0.9.0b2] - 2026-11-29

### Fixed
- **Older history was never fetched.** It was asked for in an extra request, but the four scheduled polls already use the four requests a day allowed per account. The regular poll now asks for the longer window itself and steps down one poll at a time when the bank refuses.
- **A new consent waited for the daily cap.** The first poll after reauthorisation now runs at once, which is when banks most often release older history.

## [0.9.0b1] - 2026-11-29

### Added
- **Statement page in the sidebar** (admin only): netbank-style statement per account with months, custom periods, search, reservations, in/out/net, opening and closing balance, a running balance per transaction and CSV download. Reads the local archive only.

### Changed
- The integration is now called **Bank Statements** in Home Assistant and HACS. The domain (`enablebanking`), entities, actions and stored data are unchanged.

## [0.8.0b2] - 2026-11-29

### Added
- **Older transaction history.** New option **Fetch history for (days)** (90-3650, default 3650 = 10 years). The archive asks the bank once per consent for history older than it holds, stepping down to shorter windows when the bank refuses. New sensor attributes `transactions_history_from` and `transactions_backfill_error`.
- **History survives removing the bank.** New option **Keep transaction history when this bank is removed**, on by default. Kept history moves to `.storage/enablebanking.transactions_retained` and returns when the same bank account is added again. History kept by the interim "retired archives" build on main is moved into this store automatically.

### Changed
- Removing a bank entry no longer deletes its transaction history unless the new option is turned off.

## [0.8.0b1] - 2026-11-28

Fork of upstream 0.7.1 with the local transaction extension (see [TRANSACTIONS.md](TRANSACTIONS.md)).

### Added
- **Opt-in local transaction archive and current reservations**, collected with the scheduled balance polls.
- **`enablebanking.get_archived_transactions` action** (admin only): reads the local archive without contacting the bank.
- **`enablebanking.export_transactions` action** (admin only): writes a private CSV to `config/enablebanking_exports`.

### Changed
- The extension's archive query was called `get_transactions` in 0.7.0b1. It is renamed to `get_archived_transactions`, because upstream 0.7.0 uses `get_transactions` for its live, on-demand bank query. Update scripts and automations that called the old name.

## [Upstream 0.8.0] - 2026-12-21

### Added
- **Repair issue for an account that stops updating.** When one account fails 3 polls in a row, or for more than 24 hours, a repair issue names the bank, the account and the date of the last update. Its fix starts **Reconfigure**, so you can re-link the bank. The issue disappears after the next successful poll. Rate limits do not count, since the back-off already handles them.
- **`last_success_at` attribute** on the balance sensor: when this account was last fetched successfully.

### Fixed
- **Errors on a single account were silent.** When the bank refused one account while the rest of the poll worked, the sensor kept its old balance with an empty `last_error`. `last_error` is now tracked per account, with new values `aspsp_error` (the bank refused or failed, `ASPSP_ERROR`) and `no_balance` (the bank answered without a usable balance). A rate limit on one account now shows as `rate_limited` too.
- **A skipped poll counted as a successful one.** An account skipped because of the rate-limit back-off still got a new `last_polled_at`, and its back-off was cleared early. Both now stay as they were until the account is really polled.
- **The log did not say which account failed, and repeated itself every poll.** The message now has the bank, the masked IBAN, the number of failed polls in a row and the last success. It is a warning when the failure starts or changes, and debug after that.

### Changed
- **Accounts without a name of their own** now get the bank and masked IBAN as `account_name` (`Openbank ES02…0708`) instead of the full IBAN or a code such as `0ab1a680`. An account whose IBAN is unknown keeps the code. Entity IDs and unique IDs do not change.

## [0.7.1] - 2026-11-24

### Changed
- **Installation through the Home Assistant Marketplace.** Since Home Assistant 2026.11, HACS is built into Home Assistant as the Marketplace. The README now has a Marketplace badge and install steps. An existing HACS installation moves over by itself and keeps receiving updates.

## [0.7.0] - 2026-11-05

### Added
- **`enablebanking.get_transactions` action** ([#2](https://github.com/SurfHost/ha-enablebanking/issues/2)). Fetches one account's transactions for a date range and returns them as an action response, with signed amounts (negative for money going out), a `total`, and the bank's raw payload per transaction. `date_to` may be in the future to ask for scheduled payments; whether the bank returns them is up to the bank. It only runs when called, and each call spends the account's PSD2 quota for transactions.

### Fixed
- **Non-euro accounts showed `€`** ([#3](https://github.com/SurfHost/ha-enablebanking/issues/3)). The unit was hard-coded to euro, so NOK and SEK balances were labelled as euros. The unit now follows the account currency. Euro accounts keep `€`, so their unit and long-term statistics do not change; other currencies use the ISO code. Home Assistant may ask once to update the unit of the long-term statistics for a NOK or SEK sensor (**Developer tools > Statistics**). The `currency` attribute also no longer falls back to EUR when the balance leaves the currency out but the account details have it.
- **Balance lagged a day behind** ([#12](https://github.com/SurfHost/ha-enablebanking/issues/12)). The integration preferred closing booked (`CLBD`), which only moves when the bank closes the day. It now prefers interim available (`ITAV`), which is updated during the day, and falls back to `CLBD` for banks that do not report it. Check the `balance_type` attribute to see which one your bank delivers. For some banks the available balance includes an overdraft or credit limit.

## [0.6.13] - 2026-10-11

### Fixed
- **Consent could not be renewed before it expired.** The 14-day expiry warning told you to click **Reconfigure**, but the integration had no reconfigure step, so Home Assistant never offered one. Renewal was only possible after the consent had lapsed and the reauth card appeared, by which time balances were already going stale. Each bank entry now has **Reconfigure** in its **⋮** menu. It reuses the stored private key and application ID, goes straight to a new bank link, and swaps in the new session once you paste the code. Reauth could not do this: its fast path revalidates the still-live session and finishes without reaching the bank.
- **The expiry warning pointed at a button that does not exist.** It now links to the Enable Banking integration page and names the **⋮** menu, and it disappears by itself once the consent is renewed instead of lingering until dismissed.
- **The reauth success message was not shown.** Since Home Assistant 2026.10, a flow that leaves the abort reason out gets Home Assistant's generic text instead of the integration's own. The reason is now passed explicitly, so "your balances refresh on the next scheduled poll" shows again after reauth, and after reconfigure too.

## [0.6.12] - 2026-10-11

### Fixed
- **CI failed on Home Assistant 2026.10.** Home Assistant replaced voluptuous with probatio in 2026.9, and since 2026.10 `async_show_form` is typed to take a `probatio.Schema`. The config flow still imported `voluptuous`, so strict `mypy` rejected every form schema. It now imports `probatio` and falls back to `voluptuous` on Home Assistant 2026.4 to 2026.8, which do not ship probatio. Behaviour is unchanged: at runtime Home Assistant already redirects `voluptuous` imports to probatio.
