"""Statement panel: running balance, websocket commands and panel registration."""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components import websocket_api
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.enablebanking.coordinator import EnableBankingCoordinator
from custom_components.enablebanking.models import AccountBalance, EnableBankingData
from custom_components.enablebanking.statement import (
    PANEL_URL_PATH,
    async_remove_panel,
    async_setup_panel,
    build_statement,
    combine_statements,
    ws_accounts,
    ws_note,
    ws_statement,
)
from custom_components.enablebanking.transactions import CONF_TRANSACTIONS

NOW = datetime(2026, 11, 20, 12, tzinfo=UTC)


def row(day, amount, ref, status="BOOK", party="Shop"):
    return {
        "record_id": ref,
        "date": day,
        "amount": amount,
        "currency": "DKK",
        "counterparty": party,
        "description": "",
        "status": status,
    }


def test_running_balance_walks_back_from_current_balance():
    booked = [
        row("2026-10-30", "-100.00", "a"),
        row("2026-11-02", "1000.00", "b"),
        row("2026-11-05", "-250.50", "c"),
        row("2026-12-01", "-49.50", "d"),  # after the period, before today
    ]
    s = build_statement(booked, [], date(2026, 11, 1), date(2026, 11, 30), 5000.0, "CLBD")
    assert [r["amount"] for r in s["transactions"]] == ["-250.50", "1000.00"]  # newest first
    assert s["transactions"][0]["balance"] == "5049.50"
    assert s["transactions"][1]["balance"] == "5300.00"
    assert s["opening_balance"] == "4300.00"
    assert s["closing_balance"] == "5049.50"
    assert s["total_in"] == "1000.00"
    assert s["total_out"] == "-250.50"
    assert s["net"] == "749.50"


def test_available_balance_adds_back_reservations():
    booked = [row("2026-11-05", "-100.00", "a")]
    pending = [row("", "-30.00", "p", status="PDNG")]
    s = build_statement(booked, pending, date(2026, 11, 1), date(2026, 11, 30), 870.0, "ITAV")
    assert s["transactions"][0]["balance"] == "900.00"
    assert s["pending"][0]["amount"] == "-30.00"


def test_empty_period_reports_the_balance_it_ended_with():
    booked = [row("2026-12-01", "-50.00", "a")]
    s = build_statement(booked, [], date(2026, 11, 1), date(2026, 11, 30), 950.0, "CLBD")
    assert s["transactions"] == []
    assert s["opening_balance"] == s["closing_balance"] == "1000.00"


def test_unknown_balance_leaves_balance_column_empty():
    s = build_statement(
        [row("2026-11-05", "-1.00", "a")], [], date(2026, 11, 1), date(2026, 11, 30), None, None
    )
    assert s["transactions"][0]["balance"] is None
    assert s["opening_balance"] is None


@pytest.fixture
async def bank_entry(hass):
    entry = MockConfigEntry(
        domain="enablebanking", title="Sydbank", data={}, options={CONF_TRANSACTIONS: True}
    )
    entry.add_to_hass(hass)
    bank = MagicMock()
    bank.current_accounts = {"stable-account": "uid"}
    bank.async_get_transactions_complete = AsyncMock(
        return_value=[
            {
                "entry_reference": "r1",
                "status": "BOOK",
                "booking_date": "2026-11-03",
                "transaction_amount": {"amount": "42.50", "currency": "DKK"},
                "credit_debit_indicator": "DBIT",
                "creditor": {"name": "Netto"},
            }
        ]
    )
    coordinator = EnableBankingCoordinator(hass, entry, bank)
    coordinator.data = EnableBankingData(
        accounts={
            "stable-account": AccountBalance(
                account_id="uid",
                stable_id="stable-account",
                iban="DK0000000000000001",
                name="",
                product="Budgetkonto",
                currency="DKK",
                balance=957.5,
                balance_type="CLBD",
                reference_date=None,
            )
        }
    )
    await coordinator.transactions.async_sync(bank, NOW)
    entry.runtime_data = coordinator
    websocket_api.async_register_command(hass, ws_accounts)
    websocket_api.async_register_command(hass, ws_statement)
    websocket_api.async_register_command(hass, ws_note)
    return entry


async def test_ws_accounts_and_statement(hass, hass_ws_client, bank_entry):
    client = await hass_ws_client(hass)
    with patch("homeassistant.util.dt.now", return_value=NOW):
        await client.send_json({"id": 1, "type": "enablebanking/statement/accounts"})
        result = await client.receive_json()
        assert result["success"]
        (account,) = result["result"]["accounts"]
        assert account["bank"] == "Sydbank"
        assert account["name"] == "DK0000000000000001"
        assert account["archived"] is True
        assert account["transactions_count"] == 1

        await client.send_json(
            {
                "id": 2,
                "type": "enablebanking/statement/transactions",
                "accounts": [{"entry_id": bank_entry.entry_id, "account_id": "stable-account"}],
                "date_from": "2026-11-01",
                "date_to": "2026-11-30",
            }
        )
        result = await client.receive_json()
    assert result["success"]
    statement = result["result"]
    assert statement["transactions"][0]["counterparty"] == "Netto"
    assert statement["transactions"][0]["balance"] == "957.50"
    assert statement["opening_balance"] == "1000.00"


async def test_ws_statement_errors(hass, hass_ws_client, bank_entry):
    client = await hass_ws_client(hass)
    base = {"type": "enablebanking/statement/transactions"}

    def ref(account):
        return [{"entry_id": bank_entry.entry_id, "account_id": account}]

    await client.send_json(
        {
            **base,
            "id": 1,
            "accounts": ref("nope"),
            "date_from": "2026-11-01",
            "date_to": "2026-11-30",
        }
    )
    assert (await client.receive_json())["error"]["code"] == "not_found"
    await client.send_json(
        {
            **base,
            "id": 2,
            "accounts": ref("stable-account"),
            "date_from": "2026-12-01",
            "date_to": "2026-11-30",
        }
    )
    assert (await client.receive_json())["error"]["code"] == "invalid_format"
    await client.send_json(
        {**base, "id": 3, "accounts": [], "date_from": "2026-11-01", "date_to": "2026-11-30"}
    )
    assert (await client.receive_json())["error"]["code"] == "invalid_format"


def _part(name, rows, total_in, total_out, opening, closing, currency="DKK"):
    return {
        "name": name,
        "currency": currency,
        "transactions": rows,
        "pending": [],
        "total_in": total_in,
        "total_out": total_out,
        "opening_balance": opening,
        "closing_balance": closing,
        "account": {},
    }


def test_combined_statement_tags_rows_and_sums_totals():
    a = _part(
        "Budget",
        [{"date": "2026-11-05", "amount": "-10.00", "balance": "90.00"}],
        "0",
        "-10.00",
        "100.00",
        "90.00",
    )
    b = _part(
        "Opsparing",
        [{"date": "2026-11-07", "amount": "500.00", "balance": "1500.00"}],
        "500.00",
        "0",
        "1000.00",
        "1500.00",
    )
    combined = combine_statements([("e|a", a), ("e|b", b)])
    assert [r["account_name"] for r in combined["transactions"]] == ["Opsparing", "Budget"]
    assert all(r["balance"] is None for r in combined["transactions"])
    assert combined["net"] == "490.00"
    assert combined["opening_balance"] == "1100.00"
    assert combined["closing_balance"] == "1590.00"
    assert combined["currency"] == "DKK"
    assert combined["mixed_currency"] is False

    single = combine_statements([("e|a", a)])
    assert single["transactions"][0]["balance"] == "90.00"

    unknown = _part("X", [], "0", "0", None, None, currency="EUR")
    mixed = combine_statements([("e|a", a), ("e|x", unknown)])
    assert mixed["opening_balance"] is None
    assert mixed["mixed_currency"] is True


async def test_ws_requires_admin(hass, hass_ws_client, hass_admin_user, bank_entry):
    hass_admin_user.groups = []
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "enablebanking/statement/accounts"})
    result = await client.receive_json()
    assert not result["success"]
    assert result["error"]["code"] == "unauthorized"


async def test_panel_registered_once_and_removed(hass):
    hass.http = MagicMock()
    hass.http.async_register_static_paths = AsyncMock()
    with patch(
        "custom_components.enablebanking.statement.panel_custom.async_register_panel",
        new_callable=AsyncMock,
    ) as register:
        await async_setup_panel(hass, "1.0")
        hass.data.setdefault("frontend_panels", {})[PANEL_URL_PATH] = object()
        await async_setup_panel(hass, "1.0")
    assert register.await_count == 1
    kwargs = register.await_args.kwargs
    assert kwargs["require_admin"] is True
    assert kwargs["module_url"].endswith("enablebanking-panel.js?v=1.0")
    hass.http.async_register_static_paths.assert_awaited_once()
    with patch("custom_components.enablebanking.statement.frontend.async_remove_panel") as remove:
        async_remove_panel(hass)
    remove.assert_called_once()


async def _statement(client, entry, msg_id):
    await client.send_json(
        {
            "id": msg_id,
            "type": "enablebanking/statement/transactions",
            "accounts": [{"entry_id": entry.entry_id, "account_id": "stable-account"}],
            "date_from": "2026-11-01",
            "date_to": "2026-11-30",
        }
    )
    return (await client.receive_json())["result"]


async def test_notes_saved_shown_changed_and_cleared(hass, hass_ws_client, bank_entry):
    client = await hass_ws_client(hass)
    with patch("homeassistant.util.dt.now", return_value=NOW):
        row = (await _statement(client, bank_entry, 1))["transactions"][0]
        assert row["record_id"] == "ref:r1"
        assert row["note"] == ""

        note = {
            "type": "enablebanking/statement/note",
            "account_id": "stable-account",
            "record_id": "ref:r1",
        }
        await client.send_json({**note, "id": 2, "note": "  Gave til mor 🎁 "})
        result = await client.receive_json()
        assert result["success"] and result["result"]["note"] == "Gave til mor 🎁"
        assert (await _statement(client, bank_entry, 3))["transactions"][0]["note"] == (
            "Gave til mor 🎁"
        )

        # A sync of the same record keeps the note: notes live in their own store.
        coordinator = bank_entry.runtime_data
        await coordinator.transactions.async_sync(coordinator.client, NOW + timedelta(hours=5))
        assert (await _statement(client, bank_entry, 4))["transactions"][0]["note"]

        await client.send_json({**note, "id": 5, "note": ""})
        assert (await client.receive_json())["success"]
        assert (await _statement(client, bank_entry, 6))["transactions"][0]["note"] == ""

        await client.send_json({**note, "id": 7, "record_id": "ref:nope", "note": "x"})
        assert (await client.receive_json())["error"]["code"] == "not_found"
        await client.send_json({**note, "id": 8, "note": "x" * 501})
        assert (await client.receive_json())["error"]["code"] == "invalid_format"


async def test_notes_survive_reload_and_go_with_deleted_history(hass):
    from custom_components.enablebanking.notes import TransactionNotes

    notes = TransactionNotes(hass)
    await notes.async_set("acc", "ref:1", "Husleje december")
    reloaded = TransactionNotes(hass)
    await reloaded.async_load()
    assert reloaded.for_account("acc") == {"ref:1": "Husleje december"}
    await reloaded.async_remove_accounts({"acc"})
    again = TransactionNotes(hass)
    await again.async_load()
    assert again.for_account("acc") == {}


def test_statement_rows_carry_record_id_and_note():
    booked = [row("2026-11-05", "-10.00", "ref:a")]
    s = build_statement(
        booked, [], date(2026, 11, 1), date(2026, 11, 30), 90.0, "CLBD", {"ref:a": "Kaffe"}
    )
    assert s["transactions"][0]["record_id"] == "ref:a"
    assert s["transactions"][0]["note"] == "Kaffe"
