"""Financial data correctness, restart persistence, and safe exports."""

import csv
import io
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.enablebanking.errors import (
    EnableBankingAPIError,
    EnableBankingAuthenticationError,
    EnableBankingRateLimitError,
)
from custom_components.enablebanking.transactions import (
    TransactionArchive,
    merge_records,
    normalise,
    render_csv,
    write_csv,
)

START = date(2026, 9, 1)
END = date(2026, 10, 3)
NOW = datetime(2026, 10, 3, 12, tzinfo=UTC)


def transaction(reference="bank-1", amount="425.50", direction="DBIT", status="BOOK", **extra):
    return {
        "entry_reference": reference,
        "transaction_amount": {"amount": amount, "currency": "DKK"},
        "credit_debit_indicator": direction,
        "status": status,
        "booking_date": "2026-10-02",
        "creditor": {"name": "Bilka Vejle"},
        "remittance_information": ["Indkøb", "Æble og mælk"],
        **extra,
    }


def client(rows):
    value = MagicMock()
    value.current_accounts = {"stable-account": "uid-1"}
    value.async_get_transactions_complete = AsyncMock(return_value=rows)
    return value


def test_exact_money_and_inclusive_dates():
    raw = [transaction(), transaction("salary", "12345.67", "CRDT", booking_date="2026-09-01")]
    records = merge_records({}, raw, START, END)
    assert records["ref:bank-1"]["amount"] == "-425.50"
    assert records["ref:salary"]["amount"] == "12345.67"
    assert normalise(transaction(amount="0.10"))["amount"] == "-0.10"


def test_repeated_fetch_and_changed_nonstable_transaction_id():
    first = transaction(transaction_id="temporary-1")
    second = transaction(transaction_id="temporary-2")
    rows = merge_records({}, [first], START, END)
    assert merge_records(rows, [second], START, END) == rows
    # A bank correction updates the record with the same immutable reference.
    corrected = merge_records(rows, [transaction(amount="400.00")], START, END)
    assert len(corrected) == 1
    assert corrected["ref:bank-1"]["amount"] == "-400.00"


def test_identical_purchases_without_reference_are_not_lost_or_duplicated():
    raw = transaction(reference="")
    first = merge_records({}, [raw, raw], START, END)
    assert len(first) == 2
    assert merge_records(first, [raw, raw], START, END) == first
    assert len(merge_records(first, [raw], START, END)) == 1
    # A fetch for another period preserves older anonymous history.
    assert merge_records(first, [], date(2026, 11, 1), date(2026, 11, 2)) == first


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "invalid"])
def test_reject_invalid_money(amount):
    with pytest.raises(ValueError):
        normalise(transaction(amount=amount))


def test_conflicting_references_fail_whole_window():
    with pytest.raises(ValueError):
        merge_records({}, [transaction(), transaction(amount="1.00")], START, END)


def test_dates_and_unsupported_status():
    assert normalise(transaction(status="CNCL")) is None
    with pytest.raises(ValueError):
        normalise(transaction(booking_date=None))
    fallback = normalise(transaction(booking_date=None, value_date="2026-10-01"))
    assert fallback["date_basis"] == "value"
    assert normalise(transaction(status="PDNG", booking_date=None))["date"] == ""


async def test_sync_restart_overlap_and_new_session(hass):
    bank = client([transaction()])
    archive = TransactionArchive(hass, "test-entry")
    await archive.async_sync(bank, NOW)
    bank.async_get_transactions_complete.assert_awaited_once_with("uid-1", date(2026, 7, 6), END)
    restored = TransactionArchive(hass, "test-entry")
    await restored.async_load()
    assert restored.query(START, END)["count"] == 1
    await restored.async_sync(bank, NOW + timedelta(hours=1))
    assert bank.async_get_transactions_complete.await_count == 1
    # Same bank account, different consent UID, same history.
    bank.current_accounts = {"stable-account": "uid-2"}
    await restored.async_sync(bank, NOW + timedelta(hours=2))
    assert restored.query(START, END)["count"] == 1
    bank.async_get_transactions_complete.assert_awaited_with("uid-2", date(2026, 9, 19), END)


async def test_pending_snapshot_becomes_booked_and_vanished_holds_disappear(hass):
    bank = client([transaction(status="PDNG"), transaction("hold", status="HOLD")])
    archive = TransactionArchive(hass, "pending-entry")
    await archive.async_sync(bank, NOW)
    assert archive.query(START, END)["count"] == 0
    assert archive.query(START, END, include_pending=True)["count"] == 2
    bank.async_get_transactions_complete.return_value = [transaction()]
    await archive.async_sync(bank, NOW + timedelta(days=1))
    result = archive.query(START, END, include_pending=True)
    assert result["count"] == 1
    assert result["transactions"][0]["status"] == "BOOK"
    assert archive.status("stable-account")["pending_transactions_count"] == 0


async def test_simultaneous_booked_and_pending_same_reference(hass):
    bank = client([transaction(), transaction(status="PDNG")])
    archive = TransactionArchive(hass, "same-reference")
    await archive.async_sync(bank, NOW)
    assert archive.query(START, END, include_pending=True)["count"] == 1


@pytest.mark.parametrize("failure", [EnableBankingRateLimitError, EnableBankingAPIError])
async def test_failed_sync_preserves_history_pending_and_timestamp(hass, failure):
    bank = client([transaction(), transaction("reservation", status="PDNG")])
    archive = TransactionArchive(hass, "fail-entry")
    await archive.async_sync(bank, NOW)
    bank.async_get_transactions_complete.side_effect = failure("sanitised error")
    await archive.async_sync(bank, NOW + timedelta(days=1))
    assert archive.query(START, END, include_pending=True)["count"] == 2
    assert archive.status("stable-account")["transactions_last_sync"] == NOW.isoformat()
    assert archive.status("stable-account")["transactions_last_error"]
    # Failure backoff also survives reload.
    restored = TransactionArchive(hass, "fail-entry")
    await restored.async_load()
    await restored.async_sync(bank, NOW + timedelta(days=1, hours=1))
    assert bank.async_get_transactions_complete.await_count == 2


async def test_bad_record_rolls_back_whole_account_and_other_account_continues(hass):
    bank = client([transaction()])
    archive = TransactionArchive(hass, "partial-entry")
    await archive.async_sync(bank, NOW)
    bank.current_accounts["other-account"] = "uid-2"
    bank.async_get_transactions_complete.side_effect = [
        [transaction("new"), transaction("broken", amount="bad")],
        [transaction()],
    ]
    await archive.async_sync(bank, NOW + timedelta(days=1))
    assert archive.query(START, END, "stable-account")["count"] == 1
    assert archive.query(START, END, "other-account")["count"] == 1


async def test_reauth_error_and_removal(hass):
    bank = client([])
    bank.async_get_transactions_complete.side_effect = EnableBankingAuthenticationError("expired")
    archive = TransactionArchive(hass, "reauth-entry")
    with pytest.raises(EnableBankingAuthenticationError):
        await archive.async_sync(bank, NOW)
    assert archive.status("stable-account")["transactions_last_error"] == "reauth_required"
    await archive.async_remove()
    restored = TransactionArchive(hass, "reauth-entry")
    await restored.async_load()
    assert restored.accounts == {}


def test_csv_roundtrip_formula_protection_private_file_and_no_overwrite(tmp_path):
    row = normalise(transaction(remittance_information=['=HYPERLINK("evil")', "æ;ø\nå"]))
    row["account_id"] = "safe"
    text = render_csv([row])
    parsed = next(csv.DictReader(io.StringIO(text), delimiter=";"))
    assert parsed["description"].startswith("'=HYPERLINK")
    assert parsed["amount"] == "-425.50"
    path = Path(write_csv(str(tmp_path), text))
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.name == "enablebanking_exports"
    assert Path(write_csv(str(tmp_path), text)) != path


def test_export_directory_symlink_rejected(tmp_path):
    target = tmp_path / "www"
    target.mkdir()
    (tmp_path / "enablebanking_exports").symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError):
        write_csv(str(tmp_path), "data")
    assert list(target.iterdir()) == []


async def test_rolling_quota_survives_restart(hass):
    bank = client([transaction()])
    archive = TransactionArchive(hass, "quota")
    for hours in (0, 4, 8, 12):
        await archive.async_sync(bank, NOW + timedelta(hours=hours))
    restored = TransactionArchive(hass, "quota")
    await restored.async_load()
    await restored.async_sync(bank, NOW + timedelta(hours=16))
    assert bank.async_get_transactions_complete.await_count == 4
    await restored.async_sync(bank, NOW + timedelta(hours=24))
    assert bank.async_get_transactions_complete.await_count == 5


async def test_failed_disk_write_does_not_issue_bank_call(hass):
    archive = TransactionArchive(hass, "disk-failure")
    archive._store.async_save = AsyncMock()
    archive._store.async_load = AsyncMock(return_value=None)
    bank = client([])
    with pytest.raises(OSError, match="persisted"):
        await archive.async_sync(bank, NOW)
    bank.async_get_transactions_complete.assert_not_awaited()


async def test_repeated_pending_reference_is_not_counted_twice(hass):
    bank = client([transaction(status="PDNG"), transaction(status="PDNG")])
    archive = TransactionArchive(hass, "pending-duplicate")
    await archive.async_sync(bank, NOW)
    assert archive.query(START, END, include_pending=True)["count"] == 1
