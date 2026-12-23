"""The "Statement" sidebar panel and the admin-only websocket API behind it.

The panel reads the local transaction archive, so opening it never calls the
bank. Both the panel and its websocket commands require an administrator,
matching the admin-only archive actions.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http.server import StaticPathConfig
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .agent_instructions import async_get_instructions, async_panel_state
from .const import DOMAIN
from .coordinator import EnableBankingConfigEntry, EnableBankingCoordinator
from .entity import account_unique_id
from .notes import async_get_notes
from .transactions import CONF_TRANSACTIONS

# Same import dance as config_flow.py: probatio from HA 2026.9, voluptuous before.
try:
    import probatio as vol
except ImportError:
    import voluptuous as vol  # type: ignore[no-redef]

PANEL_URL_PATH = "enablebanking-statement"
PANEL_COMPONENT = "enablebanking-statement-panel"
STATIC_URL = "/enablebanking_static"
PANEL_FILE = "enablebanking-panel.js"
_DATA_STATIC = f"{DOMAIN}_panel_static"
_DATA_WS = f"{DOMAIN}_panel_ws"

# Balance types that already subtract reservations ("available" balances). To
# walk the booked balance back through history, reservations are added back.
_AVAILABLE_TYPES = frozenset({"ITAV", "CLAV", "OPAV", "FWAV", "XPCD"})


async def async_setup_panel(hass: HomeAssistant, version: str) -> None:
    """Register the static file, the websocket commands and the sidebar panel once."""
    # frontend & co. are after_dependencies: without the frontend (tests, minimal
    # installs) there is no panel to show, but the bank itself still works.
    if "frontend" not in hass.config.components or hass.http is None:
        return
    if not hass.data.get(_DATA_WS):
        websocket_api.async_register_command(hass, ws_accounts)
        websocket_api.async_register_command(hass, ws_statement)
        websocket_api.async_register_command(hass, ws_note)
        websocket_api.async_register_command(hass, ws_get_instructions)
        websocket_api.async_register_command(hass, ws_set_instructions)
        hass.data[_DATA_WS] = True
    if not hass.data.get(_DATA_STATIC):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), False)]
        )
        hass.data[_DATA_STATIC] = True
    if PANEL_URL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
        return
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_COMPONENT,
        sidebar_title="Kontoudtog" if hass.config.language.startswith("da") else "Statement",
        sidebar_icon="mdi:bank-outline",
        module_url=f"{STATIC_URL}/{PANEL_FILE}?v={version}",
        require_admin=True,
    )


@callback
def async_remove_panel(hass: HomeAssistant) -> None:
    """Hide the panel when no bank entry is loaded any more."""
    frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)


def _loaded_entries(hass: HomeAssistant) -> list[EnableBankingConfigEntry]:
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if isinstance(getattr(entry, "runtime_data", None), EnableBankingCoordinator)
    ]


def _account_name(hass: HomeAssistant, entry_id: str, stable_id: str, fallback: str) -> str:
    """The name the user sees on the balance sensor, including their own renames."""
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, account_unique_id(entry_id, stable_id, "balance")
    )
    state = hass.states.get(entity_id) if entity_id else None
    return state.name if state is not None and state.name else fallback


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/statement/accounts"})
@callback
def ws_accounts(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """List every bank account with its balance and archive coverage."""
    accounts: list[dict[str, Any]] = []
    for entry in _loaded_entries(hass):
        coordinator = entry.runtime_data
        enabled = bool(entry.options.get(CONF_TRANSACTIONS, False))
        stable_ids = set(coordinator.cached_stable_ids())
        if coordinator.data is not None:
            stable_ids |= set(coordinator.data.accounts)
        stable_ids |= set(coordinator.transactions.accounts)
        for stable_id in sorted(stable_ids):
            account = (
                coordinator.data.accounts.get(stable_id) if coordinator.data else None
            ) or coordinator.cached_account(stable_id)
            status = coordinator.transactions.status(stable_id)
            fallback = (account.iban or account.name) if account else stable_id[:12]
            accounts.append(
                {
                    "entry_id": entry.entry_id,
                    "bank": entry.title,
                    "account_id": stable_id,
                    "name": _account_name(hass, entry.entry_id, stable_id, fallback),
                    "iban": account.iban if account else "",
                    "currency": account.currency if account else "",
                    "balance": account.balance if account else None,
                    "balance_type": account.balance_type if account else None,
                    "transactions_enabled": enabled,
                    "archived": stable_id in coordinator.transactions.accounts,
                    **status,
                }
            )
    accounts.sort(key=lambda a: (a["bank"].lower(), a["name"].lower()))
    connection.send_result(msg["id"], {"accounts": accounts})


def _amount(row: dict[str, Any]) -> Decimal:
    try:
        return Decimal(str(row.get("amount", "0")))
    except InvalidOperation:
        return Decimal(0)


def build_statement(
    booked: list[dict[str, Any]],
    pending: list[dict[str, Any]],
    start: date,
    end: date,
    balance: float | None,
    balance_type: str | None,
    notes: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Shape archive rows into a statement with a running booked balance.

    ``booked`` must hold every booked row from ``start`` up to today, so the
    balance can be walked back from the current one. The running balance is an
    estimate: it is only as complete as the archive, and it assumes the bank's
    current balance already includes every booked row.
    """
    booked = sorted(booked, key=lambda r: (r["date"], r.get("record_id", "")))
    anchor: Decimal | None = None
    if balance is not None:
        anchor = Decimal(str(balance))
        if (balance_type or "").upper() in _AVAILABLE_TYPES:
            anchor -= sum((_amount(r) for r in pending), Decimal(0))

    running: list[Decimal | None] = [None] * len(booked)
    if anchor is not None:
        after = Decimal(0)
        for index in range(len(booked) - 1, -1, -1):
            running[index] = anchor - after
            after += _amount(booked[index])

    rows = []
    total_in = total_out = Decimal(0)
    opening: Decimal | None = None
    closing: Decimal | None = None
    for row, balance_after in zip(booked, running, strict=True):
        if not start.isoformat() <= row["date"] <= end.isoformat():
            continue
        amount = _amount(row)
        if opening is None and balance_after is not None:
            opening = balance_after - amount
        if balance_after is not None:
            closing = balance_after
        if amount >= 0:
            total_in += amount
        else:
            total_out += amount
        rows.append(
            {
                "record_id": row.get("record_id", ""),
                "note": (notes or {}).get(row.get("record_id", ""), ""),
                "date": row["date"],
                "amount": format(amount, "f"),
                "currency": row.get("currency", ""),
                "counterparty": row.get("counterparty", ""),
                "description": row.get("description", ""),
                "balance": None if balance_after is None else format(balance_after, ".2f"),
            }
        )
    if opening is None and anchor is not None:
        # No movement in the period: the balance is whatever it was at its end.
        later = sum((_amount(r) for r in booked if r["date"] > end.isoformat()), Decimal(0))
        opening = closing = anchor - later
    rows.reverse()  # newest first, like a netbank
    return {
        "transactions": rows,
        "pending": [
            {
                "date": row.get("date", ""),
                "amount": format(_amount(row), "f"),
                "currency": row.get("currency", ""),
                "counterparty": row.get("counterparty", ""),
                "description": row.get("description", ""),
                "status": row.get("status", ""),
            }
            for row in pending
        ],
        "total_in": format(total_in, "f"),
        "total_out": format(total_out, "f"),
        "net": format(total_in + total_out, "f"),
        "opening_balance": None if opening is None else format(opening, ".2f"),
        "closing_balance": None if closing is None else format(closing, ".2f"),
    }


def _account_statement(
    hass: HomeAssistant,
    entry_id: str,
    stable_id: str,
    start: date,
    end: date,
    notes: dict[str, str],
) -> dict[str, Any] | None:
    """One account's statement, or None when it has no archive."""
    entry = hass.config_entries.async_get_entry(entry_id)
    coordinator = getattr(entry, "runtime_data", None) if entry else None
    if not isinstance(coordinator, EnableBankingCoordinator):
        return None
    archive = coordinator.transactions
    if stable_id not in archive.accounts:
        return None
    today = dt_util.now().date()
    until = max(end, today) + timedelta(days=1)
    result = archive.query(start, until, stable_id, include_pending=True)
    rows = result["transactions"]
    account = (
        coordinator.data.accounts.get(stable_id) if coordinator.data else None
    ) or coordinator.cached_account(stable_id)
    statement = build_statement(
        [r for r in rows if r.get("status") == "BOOK"],
        [r for r in rows if r.get("status") != "BOOK"],
        start,
        end,
        account.balance if account else None,
        account.balance_type if account else None,
        notes,
    )
    fallback = (account.iban or account.name) if account else stable_id[:12]
    statement["name"] = _account_name(hass, entry_id, stable_id, fallback)
    statement["currency"] = account.currency if account else ""
    statement["account"] = result["accounts"].get(stable_id, {})
    return statement


def combine_statements(parts: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    """Merge per-account statements into one, newest first.

    Each row is tagged with its account. The per-row balance only makes sense
    for a single account, so it is dropped when several are combined. Totals
    and balances are summed; ``mixed_currency`` says when that adds apples and
    pears.
    """
    single = len(parts) == 1
    transactions: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    total_in = total_out = Decimal(0)
    opening: Decimal | None = Decimal(0)
    closing: Decimal | None = Decimal(0)
    currencies: set[str] = set()
    for key, part in parts:
        tag = {"account_key": key, "account_name": part["name"]}
        for row in part["transactions"]:
            transactions.append({**row, **tag, **({} if single else {"balance": None})})
        pending.extend({**row, **tag} for row in part["pending"])
        total_in += Decimal(part["total_in"])
        total_out += Decimal(part["total_out"])
        for name in ("opening_balance", "closing_balance"):
            value = part[name]
            current = opening if name == "opening_balance" else closing
            if value is None or current is None:
                current = None
            else:
                current += Decimal(value)
            if name == "opening_balance":
                opening = current
            else:
                closing = current
        if part.get("currency"):
            currencies.add(part["currency"])
    transactions.sort(key=lambda r: r["date"], reverse=True)
    pending.sort(key=lambda r: r.get("date") or "9999", reverse=True)
    return {
        "transactions": transactions,
        "pending": pending,
        "total_in": format(total_in, "f"),
        "total_out": format(total_out, "f"),
        "net": format(total_in + total_out, "f"),
        "opening_balance": None if opening is None else format(opening, ".2f"),
        "closing_balance": None if closing is None else format(closing, ".2f"),
        "currency": next(iter(currencies)) if len(currencies) == 1 else "",
        "mixed_currency": len(currencies) > 1,
        "accounts": {key: part["account"] for key, part in parts},
    }


_ACCOUNT_REF = vol.Schema({vol.Required("entry_id"): str, vol.Required("account_id"): str})


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/statement/transactions",
        vol.Required("accounts"): [_ACCOUNT_REF],
        vol.Required("date_from"): str,
        vol.Required("date_to"): str,
    }
)
@async_response
async def ws_statement(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return a statement for one or more accounts over a period, from the archive."""
    try:
        start = date.fromisoformat(msg["date_from"])
        end = date.fromisoformat(msg["date_to"])
    except ValueError:
        connection.send_error(msg["id"], "invalid_format", "Dates must be YYYY-MM-DD")
        return
    if start > end:
        connection.send_error(msg["id"], "invalid_format", "date_from is after date_to")
        return
    if not msg["accounts"]:
        connection.send_error(msg["id"], "invalid_format", "Select at least one account")
        return
    notes = await async_get_notes(hass)
    parts: list[tuple[str, dict[str, Any]]] = []
    for ref in msg["accounts"]:
        part = _account_statement(
            hass,
            ref["entry_id"],
            ref["account_id"],
            start,
            end,
            notes.for_account(ref["account_id"]),
        )
        if part is None:
            connection.send_error(
                msg["id"], "not_found", "No transaction archive for a selected account"
            )
            return
        parts.append((f"{ref['entry_id']}|{ref['account_id']}", part))
    connection.send_result(msg["id"], combine_statements(parts))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/statement/note",
        vol.Required("account_id"): str,
        vol.Required("record_id"): str,
        vol.Required("note"): str,
    }
)
@async_response
async def ws_note(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Save, change or (with an empty text) delete the note on one transaction."""
    stable_id = msg["account_id"]
    record_id = msg["record_id"]
    known = any(
        record_id in entry.runtime_data.transactions.accounts.get(stable_id, {}).get("records", {})
        for entry in _loaded_entries(hass)
    )
    if not known:
        connection.send_error(msg["id"], "not_found", "No such transaction in the archive")
        return
    notes = await async_get_notes(hass)
    try:
        await notes.async_set(stable_id, record_id, msg["note"])
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_format", str(err))
        return
    except OSError:
        connection.send_error(msg["id"], "home_assistant_error", "The note could not be saved")
        return
    connection.send_result(msg["id"], {"note": msg["note"].strip()})


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/statement/instructions"})
@async_response
async def ws_get_instructions(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """The user's standing instructions for AI agents, and who changed them last."""
    instructions = await async_get_instructions(hass)
    connection.send_result(msg["id"], await async_panel_state(hass, instructions))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/statement/instructions/set",
        vol.Optional("text"): str,
        vol.Optional("allow_agent_edit"): bool,
        vol.Optional("users"): [str],
        vol.Optional("restore_previous"): bool,
    }
)
@async_response
async def ws_set_instructions(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Save the text, switch agent editing on or off, or go back one version."""
    instructions = await async_get_instructions(hass)
    try:
        if "allow_agent_edit" in msg:
            await instructions.async_set_allow_agent_edit(msg["allow_agent_edit"])
        if "users" in msg:
            await instructions.async_set_users(msg["users"])
        if msg.get("restore_previous"):
            await instructions.async_restore_previous()
        elif "text" in msg:
            await instructions.async_set(msg["text"])
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_format", str(err))
        return
    except OSError:
        connection.send_error(msg["id"], "home_assistant_error", "Could not save")
        return
    connection.send_result(msg["id"], await async_panel_state(hass, instructions))
