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
    RetainedArchive,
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


async def test_refused_account_is_recorded_and_others_continue(hass):
    bank = client([])
    bank.current_accounts = {"stable-account": "uid-1", "other-account": "uid-2"}
    bank.async_get_transactions_complete.side_effect = [
        EnableBankingAuthenticationError("403"),
        [transaction()],
    ]
    archive = TransactionArchive(hass, "refused-account")
    await archive.async_sync(bank, NOW)  # no exception: no reauthorisation from here
    assert archive.status("stable-account")["transactions_last_error"] == "access_denied"
    assert archive.query(START, END, "other-account")["count"] == 1
    await archive.async_remove()
    restored = TransactionArchive(hass, "refused-account")
    await restored.async_load()
    assert restored.accounts == {}


async def test_history_window_answered_with_access_denied_steps_down(hass):
    bank = client([])
    bank.async_get_transactions_complete.side_effect = [
        EnableBankingAuthenticationError("403 for old dates"),
        [transaction()],
    ]
    archive = TransactionArchive(hass, "denied-history")
    await archive.async_sync(bank, NOW, 3650)
    status = archive.status("stable-account")
    assert status["transactions_last_error"] == "history_refused"
    assert status["transactions_backfill_error"] == "refused_3650_days"
    await archive.async_sync(bank, NOW + timedelta(hours=4), 3650)
    assert bank.async_get_transactions_complete.await_args.args[1] == END - timedelta(days=1824)
    assert archive.status("stable-account")["transactions_last_error"] == ""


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


def dated(reference, day):
    return transaction(reference, booking_date=day)


async def test_first_poll_asks_for_full_history_in_one_request(hass):
    bank = client([])
    bank.async_get_transactions_complete.return_value = [
        transaction(),
        dated("old", "2020-01-15"),
    ]
    archive = TransactionArchive(hass, "backfill")
    await archive.async_sync(bank, NOW, 3650)
    bank.async_get_transactions_complete.assert_awaited_once_with(
        "uid-1", END - timedelta(days=3649), END
    )
    assert archive.query(date(2020, 1, 1), END)["count"] == 2
    status = archive.status("stable-account")
    assert status["transactions_history_from"] == (END - timedelta(days=3649)).isoformat()
    assert status["transactions_backfill_error"] == ""
    # Covered now: the next poll only asks for the recent overlap window.
    await archive.async_sync(bank, NOW + timedelta(hours=5), 3650)
    assert bank.async_get_transactions_complete.await_args.args[1] == date(2026, 9, 19)


async def test_history_arrives_even_when_regular_polls_use_the_whole_cap(hass):
    """Regression: four polls a day left no room for a separate history request."""
    archive = TransactionArchive(hass, "saturated")
    bank = client([transaction()])
    polls = [NOW + timedelta(hours=h) for h in (0, 4, 8, 12, 24, 28, 32, 36)]
    for when in polls[:4]:
        await archive.async_sync(bank, when)  # 90 days, as before the option existed
    assert archive.status("stable-account")["transactions_history_from"] == "2026-07-06"
    bank.async_get_transactions_complete.return_value = [dated("old", "2019-05-01")]
    await archive.async_sync(bank, polls[4], 3650)
    assert bank.async_get_transactions_complete.await_count == 5
    assert archive.query(date(2019, 1, 1), END)["count"] == 2


async def test_refused_history_steps_down_one_poll_at_a_time(hass):
    archive = TransactionArchive(hass, "step-down")
    bank = client([])
    bank.async_get_transactions_complete.side_effect = [
        EnableBankingAPIError("too old"),
        EnableBankingAPIError("too old"),
        [transaction(), dated("older", "2025-01-10")],
    ]
    for hours in (0, 4, 8):
        await archive.async_sync(bank, NOW + timedelta(hours=hours), 3650)
    starts = [c.args[1] for c in bank.async_get_transactions_complete.await_args_list]
    assert starts == [
        END - timedelta(days=3649),
        END - timedelta(days=1824),
        END - timedelta(days=729),
    ]
    status = archive.status("stable-account")
    assert status["transactions_history_from"] == (END - timedelta(days=729)).isoformat()
    assert status["transactions_last_error"] == ""
    assert archive.query(date(2025, 1, 1), END)["count"] == 2


async def test_refused_history_falls_back_and_waits_for_new_consent(hass):
    archive = TransactionArchive(hass, "refused")
    bank = client([])
    bank.async_get_transactions_complete.side_effect = [EnableBankingAPIError("no")] * 5 + [
        [transaction()],
        [transaction()],
    ]
    for hours in (0, 4, 8, 12, 24, 28):
        await archive.async_sync(bank, NOW + timedelta(hours=hours), 3650)
    starts = [c.args[1] for c in bank.async_get_transactions_complete.await_args_list]
    # Every longer window refused: the regular 90-day window (the poll is a day later).
    assert starts[-1] == (NOW + timedelta(hours=28)).date() - timedelta(days=89)
    assert archive.status("stable-account")["transactions_last_error"] == ""
    assert archive.status("stable-account")["transactions_backfill_error"] == "refused_180_days"
    # Still refused under this consent: regular overlap window only.
    await archive.async_sync(bank, NOW + timedelta(hours=32), 3650)
    assert bank.async_get_transactions_complete.await_args.args[1] == date(2026, 9, 20)
    # A new consent asks for the longest window again, straight away.
    bank.current_accounts = {"stable-account": "uid-2"}
    bank.async_get_transactions_complete.side_effect = [[dated("old", "2018-03-01")]]
    await archive.async_sync(bank, NOW + timedelta(hours=33), 3650)
    call = bank.async_get_transactions_complete.await_args
    assert call.args[0] == "uid-2"
    assert call.args[1] == (NOW + timedelta(hours=33)).date() - timedelta(days=3649)
    assert archive.query(date(2018, 1, 1), END)["count"] == 2


async def test_rate_limited_history_is_not_counted_as_refused(hass):
    archive = TransactionArchive(hass, "backfill-rate")
    bank = client([])
    bank.async_get_transactions_complete.side_effect = [
        EnableBankingRateLimitError("slow down"),
        [transaction()],
    ]
    await archive.async_sync(bank, NOW, 365)
    assert archive.accounts["stable-account"]["backfill_refused"] == []
    await archive.async_sync(bank, NOW + timedelta(hours=4), 365)
    assert bank.async_get_transactions_complete.await_args.args[1] == END - timedelta(days=364)


async def test_ninety_days_makes_no_backfill_call(hass):
    bank = client([transaction()])
    archive = TransactionArchive(hass, "no-backfill")
    await archive.async_sync(bank, NOW)
    assert bank.async_get_transactions_complete.await_count == 1


async def test_retained_history_survives_removal_and_returns(hass):
    bank = client([transaction(), dated("older", "2026-08-01")])
    archive = TransactionArchive(hass, "first-entry")
    await archive.async_sync(bank, NOW)
    await archive.async_retain()

    gone = TransactionArchive(hass, "first-entry")
    await gone.async_load()
    assert gone.accounts == {}
    retained = RetainedArchive(hass)
    await retained.async_load()
    kept = retained.accounts["stable-account"]
    assert set(kept["records"]) == {"ref:bank-1", "ref:older"}
    assert "attempts" not in kept and "pending" not in kept

    # The same bank account added again under a new entry picks it up.
    later = NOW + timedelta(days=30)
    bank.async_get_transactions_complete.return_value = [dated("new", "2026-10-30")]
    readded = TransactionArchive(hass, "second-entry")
    await readded.async_sync(bank, later)
    result = readded.query(date(2026, 7, 1), later.date())
    assert {row["record_id"] for row in result["transactions"]} == {
        "ref:bank-1",
        "ref:older",
        "ref:new",
    }
    assert readded.status("stable-account")["transactions_history_from"] == "2026-07-06"
    emptied = RetainedArchive(hass)
    await emptied.async_load()
    assert emptied.accounts == {}


async def test_retaining_twice_merges_instead_of_replacing(hass):
    bank = client([dated("a", "2026-09-10")])
    first = TransactionArchive(hass, "entry-a")
    await first.async_sync(bank, NOW)
    await first.async_retain()
    other = client([dated("b", "2026-09-20")])
    other.current_accounts = {"stable-account": "uid-9"}
    second = TransactionArchive(hass, "entry-b")
    second.accounts = {}  # does not adopt: simulate an archive made before retention
    second._async_adopt_retained = AsyncMock()
    await second.async_sync(other, NOW)
    await second.async_retain()
    retained = RetainedArchive(hass)
    await retained.async_load()
    assert set(retained.accounts["stable-account"]["records"]) == {"ref:a", "ref:b"}


async def test_archives_from_the_retired_index_build_are_picked_up(hass):
    from homeassistant.helpers.storage import Store

    bank = client([dated("legacy", "2026-08-15")])
    old = TransactionArchive(hass, "removed-entry")
    await old.async_sync(bank, NOW)
    live = TransactionArchive(hass, "live-entry")
    await live.async_sync(client([dated("live", "2026-09-15")]), NOW)
    hass.config_entries.async_get_entry = MagicMock(
        side_effect=lambda entry_id: object() if entry_id == "live-entry" else None
    )
    index = Store(hass, 1, "enablebanking.retired_archives")
    await index.async_save({'["DK", "Sydbank", "personal"]': ["removed-entry", "live-entry"]})

    readded = TransactionArchive(hass, "new-entry")
    bank.async_get_transactions_complete.return_value = []
    await readded.async_sync(bank, NOW + timedelta(days=1))
    assert "ref:legacy" in readded.accounts["stable-account"]["records"]

    for key in ("removed-entry",):
        gone = TransactionArchive(hass, key)
        await gone.async_load()
        assert gone.accounts == {}
    still = TransactionArchive(hass, "live-entry")
    await still.async_load()
    assert "ref:live" in still.accounts["stable-account"]["records"]
    assert await Store(hass, 1, "enablebanking.retired_archives").async_load() is None


async def test_oldest_is_the_oldest_stored_transaction_not_the_request(hass):
    bank = client([dated("first", "2021-06-01"), transaction()])
    archive = TransactionArchive(hass, "oldest")
    await archive.async_sync(bank, NOW, 3650)
    status = archive.status("stable-account")
    assert status["transactions_history_from"] == (END - timedelta(days=3649)).isoformat()
    assert status["transactions_oldest"] == "2021-06-01"
    assert TransactionArchive(hass, "empty").status("x")["transactions_oldest"] is None
