"""Private transaction archive and current pending snapshot (never an entity attribute)."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import os
import tempfile
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .api import EnableBankingClient
from .const import DOMAIN
from .errors import (
    EnableBankingAPIError,
    EnableBankingAuthenticationError,
    EnableBankingConnectionError,
    EnableBankingRateLimitError,
    EnableBankingSessionError,
)

CONF_TRANSACTIONS = "transactions_enabled"
CONF_HISTORY_DAYS = "history_days"
CONF_KEEP_ON_REMOVE = "keep_archive_on_remove"
INITIAL_DAYS = 90
MAX_HISTORY_DAYS = 3650
# What the options default to: ask for as much as possible. The low-level
# async_sync() keeps INITIAL_DAYS as its own default.
DEFAULT_HISTORY_DAYS = MAX_HISTORY_DAYS
# Older history is asked for in shrinking steps: when a bank refuses one
# window, the next attempt asks for a shorter one. Each step is one request.
BACKFILL_STEPS = (3650, 1825, 730, 365, 180)
RETAINED_KEY = f"{DOMAIN}.transactions_retained"
LEGACY_RETIRED_KEY = f"{DOMAIN}.retired_archives"
# Fields that describe one config entry's polling, not the account's history.
_VOLATILE_FIELDS = (
    "attempts",
    "last_attempt",
    "session_uid",
    "pending",
    "last_error",
    "last_success",
    "backfill_session",
    "backfill_refused",
    "backfill_error",
)
OVERLAP_DAYS = 14
POLL_INTERVAL = timedelta(hours=4)


def _date(value: Any) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise ValueError("Invalid transaction date")
    return date.fromisoformat(value).isoformat()


def normalise(raw: dict[str, Any]) -> dict[str, str] | None:
    """Keep only booked records and necessary fields; never round money via float."""
    status = raw.get("status")
    if status not in ("BOOK", "PDNG", "HOLD"):
        if status in ("CNCL", "RJCT", "SCHD", "OTHR"):
            return None
        raise ValueError("Missing or invalid transaction status")
    try:
        amount = Decimal(raw["transaction_amount"]["amount"])
        currency = raw["transaction_amount"]["currency"]
        direction = raw["credit_debit_indicator"]
        if not amount.is_finite() or direction not in {"CRDT", "DBIT"}:
            raise ValueError("Invalid transaction amount or direction")
        if not isinstance(currency, str) or not currency:
            raise ValueError("Missing currency")
        amount = abs(amount) if direction == "CRDT" else -abs(amount)
        booking = _date(raw.get("booking_date"))
        value = _date(raw.get("value_date"))
        transaction = _date(raw.get("transaction_date"))
        # An undated record cannot be placed in a period reliably: fail the
        # account sync, keeping the last complete snapshot instead of dropping it.
        effective = booking or value or transaction
        if not effective and status == "BOOK":
            raise ValueError("Booked transaction has no date")
        reference = raw.get("entry_reference") or ""
        if not isinstance(reference, str):
            raise ValueError("Invalid entry reference")
        remittance = raw.get("remittance_information") or []
        if not isinstance(remittance, list) or any(not isinstance(x, str) for x in remittance):
            raise ValueError("Invalid remittance information")
        party = raw.get("creditor" if direction == "DBIT" else "debtor") or {}
        name = party.get("name") or ""
        if not isinstance(name, str):
            raise ValueError("Invalid counterparty")
        return {
            "entry_reference": reference,
            "date": effective,
            "date_basis": "booking"
            if booking
            else "value"
            if value
            else "transaction"
            if transaction
            else "unknown",
            "booking_date": booking,
            "value_date": value,
            "transaction_date": transaction,
            "amount": format(amount, "f"),
            "currency": currency,
            "counterparty": name,
            "description": " | ".join(remittance),
            "status": status,
        }
    except (KeyError, TypeError, AttributeError, InvalidOperation) as err:
        raise ValueError("Malformed booked transaction") from err


def merge_records(
    previous: dict[str, dict[str, str]],
    raw_rows: list[dict[str, Any]],
    start: date,
    end: date,
) -> dict[str, dict[str, str]]:
    """Merge a complete window, retaining identical purchases without bank IDs.

    Bank references are immutable per stable account. Anonymous records are a
    multiset snapshot of the fetched window: two identical purchases remain two.
    They cannot be reconciled across arbitrary bank text/date changes; see README.
    """
    result = {
        key: dict(row)
        for key, row in previous.items()
        if not (key.startswith("anon:") and start.isoformat() <= row["date"] <= end.isoformat())
    }
    occurrences: Counter[str] = Counter()
    seen_references: dict[str, dict[str, str]] = {}
    for raw in raw_rows:
        row = normalise(raw)
        if (
            row is None
            or row["status"] != "BOOK"
            or not start.isoformat() <= row["date"] <= end.isoformat()
        ):
            continue
        if row["entry_reference"]:
            key = "ref:" + row["entry_reference"]
            if key in seen_references and seen_references[key] != row:
                raise ValueError("Conflicting records for one bank reference")
            seen_references[key] = row
        else:
            digest = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
            occurrences[digest] += 1
            key = f"anon:{digest}:{occurrences[digest]}"
        result[key] = row
    return result


class TransactionArchive:
    """One archive per config entry; account keys survive bank reauthorisation."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry_id}.transactions", private=True, atomic_writes=True
        )
        self.accounts: dict[str, Any] = {}
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        data = await self._store.async_load()
        if data is not None:
            # Corruption must not silently replace a financial archive with an empty file.
            if not isinstance(data.get("accounts"), dict):
                raise ValueError("Invalid transaction archive")
            self.accounts = data["accounts"]

    async def async_remove(self) -> None:
        await self._store.async_remove()

    async def _save(self) -> None:
        snapshot = deepcopy({"accounts": self.accounts})
        await self._store.async_save(snapshot)
        # Store logs filesystem write errors instead of raising them. Verify
        # persistence before reporting success or issuing a quota-consuming call.
        reader: Store[dict[str, Any]] = Store(self._store.hass, 1, self._store.key)
        if await reader.async_load() != snapshot:
            raise OSError("Transaction archive could not be persisted")

    async def async_sync(
        self, client: EnableBankingClient, now: datetime, history_days: int = INITIAL_DAYS
    ) -> None:
        """Poll at most four times per rolling 24 h; persist attempts before I/O.

        Each account is committed only after all pages validate. A failure for
        one account does not prevent other accounts from being fetched. After a
        successful poll, older history is requested once per consent when
        ``history_days`` reaches further back than the archive does.
        """
        async with self._lock:
            await self._async_adopt_retained(list(client.current_accounts))
            for stable_id, uid in client.current_accounts.items():
                account = self.accounts.setdefault(stable_id, {"records": {}})
                attempts = [
                    value
                    for value in account.get("attempts", [])
                    if now - datetime.fromisoformat(value) < timedelta(days=1)
                ]
                if len(attempts) >= 4:
                    continue
                attempt = account.get("last_attempt")
                new_consent = account.get("session_uid") != uid
                if (
                    attempt
                    and not new_consent
                    and now - datetime.fromisoformat(attempt) < POLL_INTERVAL
                ):
                    continue
                end = now.date()
                last_success = account.get("last_success")
                start = (
                    datetime.fromisoformat(last_success).date() - timedelta(days=OVERLAP_DAYS)
                    if last_success
                    else end - timedelta(days=INITIAL_DAYS - 1)
                )
                account["attempts"] = [*attempts, now.isoformat()]
                account["last_attempt"] = now.isoformat()
                account["session_uid"] = uid
                account["last_error"] = "interrupted"
                await self._save()
                try:
                    raw = await client.async_get_transactions_complete(uid, start, end)
                    records = merge_records(account["records"], raw, start, end)
                    booked_refs = {row["entry_reference"] for row in records.values()}
                    pending = []
                    seen_pending: dict[str, dict[str, str]] = {}
                    for item in raw:
                        row = normalise(item)
                        if row is None or row["status"] not in ("PDNG", "HOLD"):
                            continue
                        reference = row["entry_reference"]
                        if reference and reference in booked_refs:
                            continue
                        if reference and reference in seen_pending:
                            if seen_pending[reference] != row:
                                raise ValueError("Conflicting pending records for one reference")
                            continue
                        if reference:
                            seen_pending[reference] = row
                        pending.append(row)
                except (EnableBankingAuthenticationError, EnableBankingSessionError):
                    account["last_error"] = "reauth_required"
                    await self._save()
                    raise
                except EnableBankingRateLimitError:
                    account["last_error"] = "rate_limited"
                except EnableBankingConnectionError:
                    account["last_error"] = "network"
                except (EnableBankingAPIError, ValueError):
                    account["last_error"] = "invalid_response"
                else:
                    updated = {
                        **account,
                        "records": records,
                        "pending": pending,
                        "last_success": now.isoformat(),
                        "last_error": "",
                        "requested_from": account.get("requested_from", start.isoformat()),
                        "requested_to": end.isoformat(),
                    }
                    self.accounts[stable_id] = updated
                    try:
                        await self._save()
                    except Exception:
                        self.accounts[stable_id] = account
                        raise
                    continue
                await self._save()
            await self._async_backfill(client, now, history_days)

    async def _async_backfill(
        self, client: EnableBankingClient, now: datetime, history_days: int
    ) -> None:
        """Ask for history older than the archive holds, one window per account.

        Runs only for accounts whose regular poll succeeded under the current
        consent, and counts against the same four-per-24-hours cap. A bank that
        refuses a window is asked for a shorter one straight away while the cap
        allows; refused windows are retried after the next reauthorisation,
        because many banks only release older history right after strong
        customer authentication.
        """
        history_days = max(INITIAL_DAYS, min(int(history_days), MAX_HISTORY_DAYS))
        for stable_id, uid in client.current_accounts.items():
            account = self.accounts.get(stable_id)
            if (
                not account
                or account.get("session_uid") != uid
                or account.get("last_error")
                or not account.get("requested_from")
            ):
                continue
            await self._async_backfill_account(client, stable_id, uid, now, history_days)

    async def _async_backfill_account(
        self,
        client: EnableBankingClient,
        stable_id: str,
        uid: str,
        now: datetime,
        history_days: int,
    ) -> None:
        """Try ever shorter windows in one go, until one works or the cap is hit.

        Trying them in one go matters: banks that only release older history
        right after strong customer authentication close that window again soon.
        """
        end = now.date()
        while True:
            account = self.accounts[stable_id]
            covered_from = date.fromisoformat(account["requested_from"])
            if account.get("backfill_session") != uid:
                account["backfill_session"] = uid
                account["backfill_refused"] = []
            refused = set(account.get("backfill_refused", []))
            steps = sorted({history_days, *(d for d in BACKFILL_STEPS if d < history_days)})
            candidates = [
                days
                for days in reversed(steps)
                if days not in refused and end - timedelta(days=days - 1) < covered_from
            ]
            if not candidates:
                return
            attempts = [
                value
                for value in account.get("attempts", [])
                if now - datetime.fromisoformat(value) < timedelta(days=1)
            ]
            if len(attempts) >= 4:
                return
            days = candidates[0]
            start = end - timedelta(days=days - 1)
            stop = covered_from - timedelta(days=1)
            account["attempts"] = [*attempts, now.isoformat()]
            account["backfill_error"] = "interrupted"
            await self._save()
            try:
                raw = await client.async_get_transactions_complete(uid, start, stop)
                records = merge_records(account["records"], raw, start, stop)
            except (EnableBankingAuthenticationError, EnableBankingSessionError):
                account["backfill_error"] = "reauth_required"
            except EnableBankingRateLimitError:
                account["backfill_error"] = "rate_limited"
            except EnableBankingConnectionError:
                account["backfill_error"] = "network"
            except (EnableBankingAPIError, ValueError):
                account["backfill_refused"] = sorted(refused | {days})
                account["backfill_error"] = f"refused_{days}_days"
                await self._save()
                continue
            else:
                updated = {
                    **account,
                    "records": records,
                    "requested_from": start.isoformat(),
                    "backfill_error": "",
                }
                self.accounts[stable_id] = updated
                try:
                    await self._save()
                except Exception:
                    self.accounts[stable_id] = account
                    raise
                return
            await self._save()
            return

    async def _async_adopt_retained(self, stable_ids: list[str]) -> None:
        """Take over history kept from a removed entry for the same bank account."""
        missing = [key for key in stable_ids if key not in self.accounts]
        if not missing:
            return
        retained = RetainedArchive(self._store.hass)
        await retained.async_load()
        await retained.async_import_legacy()
        adopted = [key for key in missing if key in retained.accounts]
        if not adopted:
            return
        for key in adopted:
            kept = retained.accounts[key]
            self.accounts[key] = {
                "records": deepcopy(kept.get("records", {})),
                "retained_from": kept.get("requested_from"),
            }
        await self._save()
        for key in adopted:
            retained.accounts.pop(key, None)
        await retained.async_save()

    async def async_retain(self) -> None:
        """Move this archive's history into the retained store, then delete it.

        Used when a bank entry is removed with "keep the archive" on. History of
        the same bank account already in the retained store is merged, never
        replaced. Polling state and reservations are dropped.
        """
        await self.async_load()
        if self.accounts:
            retained = RetainedArchive(self._store.hass)
            await retained.async_load()
            retained.merge(self.accounts)
            await retained.async_save()
        await self.async_remove()

    def status(self, stable_id: str) -> dict[str, Any]:
        account = self.accounts.get(stable_id, {})
        return {
            "transactions_count": len(account.get("records", {})),
            "pending_transactions_count": len(account.get("pending", [])),
            "transactions_last_sync": account.get("last_success"),
            "transactions_last_error": account.get("last_error", "not_synced"),
            "transactions_history_from": _history_from(account),
            "transactions_backfill_error": account.get("backfill_error", ""),
        }

    def query(
        self, start: date, end: date, stable_id: str | None = None, include_pending: bool = False
    ) -> dict[str, Any]:
        """Read a snapshot without bank calls; never infer data completeness."""
        if start > end:
            raise ValueError("date_from must not be after date_to")
        ids = [stable_id] if stable_id else sorted(self.accounts)
        if not ids or any(key not in self.accounts for key in ids):
            raise ValueError("No transaction archive for the selected account(s)")
        rows: list[dict[str, Any]] = []
        status: dict[str, Any] = {}
        for key in ids:
            account = self.accounts[key]
            status[key] = {
                **self.status(key),
                "requested_from": account.get("requested_from"),
                "requested_to": account.get("requested_to"),
                "range_requested": bool(
                    account.get("requested_from", "9999") <= start.isoformat()
                    and account.get("requested_to", "") >= end.isoformat()
                ),
            }
            for record_id, row in account["records"].items():
                if start.isoformat() <= row["date"] <= end.isoformat():
                    rows.append({"account_id": key, "record_id": record_id, **row})
            if include_pending:
                for index, row in enumerate(account.get("pending", [])):
                    if not row["date"] or start.isoformat() <= row["date"] <= end.isoformat():
                        rows.append({"account_id": key, "record_id": f"pending:{index}", **row})
        rows.sort(key=lambda row: (row["date"], row["account_id"], row["record_id"]))
        return deepcopy({"transactions": rows, "accounts": status, "count": len(rows)})


def _history_from(account: dict[str, Any]) -> str | None:
    """The earliest day the archive asked the bank for, including kept history."""
    values = [v for v in (account.get("requested_from"), account.get("retained_from")) if v]
    return min(values) if values else None


class RetainedArchive:
    """History kept after its bank entry was removed, keyed by stable account id.

    One store for the whole integration, so a re-added bank picks its history up
    again. Delete ``.storage/enablebanking.transactions_retained`` to erase it.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, RETAINED_KEY, private=True, atomic_writes=True
        )
        self.accounts: dict[str, Any] = {}

    async def async_load(self) -> None:
        data = await self._store.async_load()
        if data is not None:
            if not isinstance(data.get("accounts"), dict):
                raise ValueError("Invalid retained transaction archive")
            self.accounts = data["accounts"]

    async def async_save(self) -> None:
        snapshot = deepcopy({"accounts": self.accounts})
        await self._store.async_save(snapshot)
        reader: Store[dict[str, Any]] = Store(self._store.hass, 1, self._store.key)
        if await reader.async_load() != snapshot:
            raise OSError("Retained transaction archive could not be persisted")

    def merge(self, accounts: dict[str, Any]) -> None:
        """Add archive accounts, merging with kept history of the same account."""
        for key, account in accounts.items():
            kept = {k: v for k, v in account.items() if k not in _VOLATILE_FIELDS}
            kept.pop("restored_archives", None)
            previous = self.accounts.get(key)
            if previous:
                kept["records"] = {**previous.get("records", {}), **kept.get("records", {})}
                froms = [
                    value for value in (_history_from(previous), _history_from(account)) if value
                ]
                kept["requested_from"] = min(froms) if froms else None
            else:
                kept["requested_from"] = _history_from(account)
            kept.pop("retained_from", None)
            self.accounts[key] = kept

    async def async_import_legacy(self) -> bool:
        """Fold archives kept by the short-lived "retired archives" index into this store.

        An earlier build kept a removed entry's archive file in place and listed
        it in ``enablebanking.retired_archives``. Those files are merged here and
        deleted, together with the index. Archives of entries that still exist
        are left alone. Returns True when anything changed.
        """
        hass = self._store.hass
        index_store: Store[dict[str, list[str]]] = Store(hass, 1, LEGACY_RETIRED_KEY)
        index = await index_store.async_load()
        if not index:
            return False
        merged: list[TransactionArchive] = []
        for entry_ids in index.values():
            for entry_id in entry_ids:
                if hass.config_entries.async_get_entry(entry_id):
                    continue
                old = TransactionArchive(hass, entry_id)
                try:
                    await old.async_load()
                except ValueError:
                    continue
                self.merge(old.accounts)
                merged.append(old)
        await self.async_save()
        for old in merged:
            await old.async_remove()
        await index_store.async_remove()
        return True


def render_csv(rows: list[dict[str, Any]]) -> str:
    """Semicolon CSV, UTF-8 BOM at write time; untrusted text is spreadsheet-safe."""
    columns = [
        "account_id",
        "entry_reference",
        "date",
        "date_basis",
        "booking_date",
        "value_date",
        "transaction_date",
        "amount",
        "currency",
        "counterparty",
        "description",
        "status",
    ]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=";", lineterminator="\r\n")
    writer.writerow(columns)
    for row in rows:
        cells = []
        for key in columns:
            cell = str(row.get(key, ""))
            # Amount is generated from Decimal, never arbitrary API text.
            if key != "amount" and cell.lstrip().startswith(("=", "+", "-", "@")):
                cell = "'" + cell
            cells.append(cell)
        writer.writerow(cells)
    return stream.getvalue()


def write_csv(config_dir: str, content: str) -> str:
    """Write a private export with an unpredictable name outside /www.

    No user-supplied paths, overwrites, or symlink traversal. All filesystem I/O
    is called from HA's executor. Exports are intentionally retained for the user.
    """
    directory = Path(config_dir) / "enablebanking_exports"
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or directory.resolve().parent != Path(config_dir).resolve():
        raise ValueError("Unsafe export directory")
    fd, path = tempfile.mkstemp(prefix="transactions_", suffix=".csv", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as handle:
            handle.write(content)
    except BaseException:
        Path(path).unlink(missing_ok=True)
        raise
    return path
