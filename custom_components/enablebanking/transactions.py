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
from collections.abc import Mapping
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .api import EnableBankingClient
from .const import CONF_ASPSP_COUNTRY, CONF_ASPSP_NAME, CONF_PSU_TYPE, DOMAIN
from .errors import (
    EnableBankingAPIError,
    EnableBankingAuthenticationError,
    EnableBankingConnectionError,
    EnableBankingRateLimitError,
    EnableBankingSessionError,
)

CONF_TRANSACTIONS = "transactions_enabled"
CONF_RESTORED_ARCHIVES = "restored_archive_entries"
INITIAL_DAYS = 90
OVERLAP_DAYS = 14
POLL_INTERVAL = timedelta(hours=4)


def _archive_scope(entry_data: Mapping[str, Any]) -> str:
    return json.dumps(
        [entry_data.get(key, "") for key in (CONF_ASPSP_COUNTRY, CONF_ASPSP_NAME, CONF_PSU_TYPE)]
    )


def _retired_archives(hass: HomeAssistant) -> Store[dict[str, list[str]]]:
    return Store(hass, 1, f"{DOMAIN}.retired_archives", private=True, atomic_writes=True)


async def async_retain_archive(
    hass: HomeAssistant, entry_id: str, entry_data: Mapping[str, Any]
) -> None:
    """Keep the per-entry file and index it for recovery after removal."""
    archive = TransactionArchive(hass, entry_id)
    await archive.async_load()
    if not archive.accounts:
        return
    lock: asyncio.Lock = hass.data.setdefault(f"{DOMAIN}_retired_archives_lock", asyncio.Lock())
    async with lock:
        store = _retired_archives(hass)
        index = await store.async_load() or {}
        entries = index.setdefault(_archive_scope(entry_data), [])
        if entry_id not in entries:
            entries.append(entry_id)
            await store.async_save(index)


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

    async def async_restore_accounts(
        self,
        hass: HomeAssistant,
        entry_id: str,
        entry_data: Mapping[str, Any],
        stable_ids: set[str],
    ) -> list[str]:
        """Import previous history only for currently authorised account IDs."""
        index = await _retired_archives(hass).async_load() or {}
        restored_from: list[str] = []
        async with self._lock:
            previous_accounts = deepcopy(self.accounts)
            for old_entry_id in reversed(index.get(_archive_scope(entry_data), [])):
                if old_entry_id == entry_id or hass.config_entries.async_get_entry(old_entry_id):
                    continue
                old = TransactionArchive(hass, old_entry_id)
                try:
                    await old.async_load()
                except ValueError:
                    continue
                shared = stable_ids.intersection(old.accounts)
                if not shared:
                    continue
                if set(old.accounts) == stable_ids:
                    restored_from.append(old_entry_id)
                for stable_id in shared:
                    old_account = old.accounts[stable_id]
                    if stable_id not in self.accounts:
                        self.accounts[stable_id] = {
                            **old_account,
                            "pending": [],
                            "restored_archives": [
                                *old_account.get("restored_archives", []),
                                old_entry_id,
                            ],
                        }
                        continue
                    current = self.accounts[stable_id]
                    imported = current.get("restored_archives", [])
                    if old_entry_id in imported:
                        continue
                    current["records"] = {**old_account.get("records", {}), **current["records"]}
                    current["restored_archives"] = [*imported, old_entry_id]
                    attempts = set(old_account.get("attempts", [])) | set(
                        current.get("attempts", [])
                    )
                    current["attempts"] = sorted(attempts)
                    if oldest := old_account.get("requested_from"):
                        current["requested_from"] = min(
                            oldest, current.get("requested_from", oldest)
                        )
            if self.accounts != previous_accounts:
                try:
                    await self._save()
                except (OSError, ValueError):
                    self.accounts = previous_accounts
                    raise
        return restored_from

    async def _save(self) -> None:
        snapshot = deepcopy({"accounts": self.accounts})
        await self._store.async_save(snapshot)
        # Store logs filesystem write errors instead of raising them. Verify
        # persistence before reporting success or issuing a quota-consuming call.
        reader: Store[dict[str, Any]] = Store(self._store.hass, 1, self._store.key)
        if await reader.async_load() != snapshot:
            raise OSError("Transaction archive could not be persisted")

    async def async_sync(self, client: EnableBankingClient, now: datetime) -> None:
        """Poll at most four times per rolling 24 h; persist attempts before I/O.

        Each account is committed only after all pages validate. A failure for
        one account does not prevent other accounts from being fetched.
        """
        async with self._lock:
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

    def status(self, stable_id: str) -> dict[str, Any]:
        account = self.accounts.get(stable_id, {})
        return {
            "transactions_count": len(account.get("records", {})),
            "pending_transactions_count": len(account.get("pending", [])),
            "transactions_last_sync": account.get("last_success"),
            "transactions_last_error": account.get("last_error", "not_synced"),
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
