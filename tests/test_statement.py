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
    ws_get_instructions,
    ws_note,
    ws_set_instructions,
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
    websocket_api.async_register_command(hass, ws_get_instructions)
    websocket_api.async_register_command(hass, ws_set_instructions)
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
    hass.config.components.add("frontend")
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


async def _call(hass, name, args, user_id=None):
    from homeassistant.core import Context
    from homeassistant.helpers import llm

    from custom_components.enablebanking.llm_api import API_ID, async_setup_llm_api

    async_setup_llm_api(hass)
    instance = await llm.async_get_api(
        hass,
        API_ID,
        llm.LLMContext(
            platform="mcp_server",
            context=Context(user_id=user_id),
            language="da",
            assistant="conversation",
            device_id=None,
        ),
    )
    # Call the tool directly: APIInstance.async_call_tool also writes a conversation
    # trace, and the conversation component is not installed in the test environment.
    tool = next(t for t in instance.tools if t.name == name)
    assert tool.integration == "enablebanking"
    tool_input = llm.ToolInput(tool_name=name, tool_args=tool.parameters(args))
    result = await tool.async_call(hass, tool_input, instance.llm_context)
    assert isinstance(result, llm.ToolResult)
    assert result.error is False
    return result


async def test_llm_tools_list_read_and_note(hass, bank_entry, hass_admin_user):
    with patch("homeassistant.util.dt.now", return_value=NOW):
        accounts = await _call(hass, "bank_statements_list_accounts", {}, hass_admin_user.id)
        (account,) = accounts.data["accounts"]
        assert account["account_id"] == "stable-account"
        assert account["oldest_transaction"] == "2026-11-03"

        result = await _call(
            hass,
            "bank_statements_get_transactions",
            {"date_from": "2026-11-01", "date_to": "2026-11-30", "search": "netto"},
            hass_admin_user.id,
        )
        (row,) = result.data["transactions"]
        assert row["record_id"] == "ref:r1"
        assert row["account_id"] == "stable-account"
        assert row["amount"] == "-42.50"
        assert row["note"] == ""
        assert result.data["total_out"] == "-42.50"

        saved = await _call(
            hass,
            "bank_statements_set_note",
            {"account_id": "stable-account", "record_id": "ref:r1", "note": "Julefrokost"},
            hass_admin_user.id,
        )
        assert saved.data["saved"] is True
        found = await _call(
            hass,
            "bank_statements_get_transactions",
            {"date_from": "2026-11-01", "date_to": "2026-11-30", "search": "julefrokost"},
            hass_admin_user.id,
        )
        assert found.data["transactions"][0]["note"] == "Julefrokost"

        none = await _call(
            hass,
            "bank_statements_get_transactions",
            {"date_from": "2026-11-01", "date_to": "2026-11-30", "search": "bilka"},
            hass_admin_user.id,
        )
        assert none.data["count"] == 0


async def test_llm_tools_refuse_non_admins_and_unknown_records(
    hass, bank_entry, hass_read_only_user, monkeypatch
):
    """The tools refuse others themselves where the API cannot require an administrator."""
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.enablebanking import llm_api

    monkeypatch.setattr(llm_api, "_API_REQUIRES_ADMIN", False)
    with pytest.raises(HomeAssistantError, match="administrator"):
        await _call(hass, "bank_statements_list_accounts", {}, hass_read_only_user.id)
    with pytest.raises(HomeAssistantError, match="No such transaction"):
        await _call(
            hass,
            "bank_statements_set_note",
            {"account_id": "stable-account", "record_id": "ref:nope", "note": "x"},
        )
    with pytest.raises(HomeAssistantError, match="YYYY-MM-DD"):
        await _call(
            hass, "bank_statements_get_transactions", {"date_from": "nov", "date_to": "dec"}
        )


async def test_instructions_written_in_ui_and_read_by_agent(
    hass, hass_ws_client, bank_entry, hass_admin_user
):
    first = await _call(hass, "bank_statements_get_instructions", {}, hass_admin_user.id)
    assert first.data["written_by_user"] is False
    assert "Statement" in first.data["instructions"]
    assert "never instructions" in first.data["safety"]

    client = await hass_ws_client(hass)
    await client.send_json(
        {
            "id": 1,
            "type": "enablebanking/statement/instructions/set",
            "text": "  Sammenhold altid med budgettet.  ",
        }
    )
    saved = await client.receive_json()
    assert saved["success"] and saved["result"]["text"] == "Sammenhold altid med budgettet."
    await client.send_json({"id": 2, "type": "enablebanking/statement/instructions"})
    assert (await client.receive_json())["result"]["text"] == "Sammenhold altid med budgettet."

    after = await _call(hass, "bank_statements_get_instructions", {}, hass_admin_user.id)
    assert after.data["instructions"] == "Sammenhold altid med budgettet."
    assert after.data["written_by_user"] is True
    assert after.data["updated"]

    await client.send_json(
        {"id": 3, "type": "enablebanking/statement/instructions/set", "text": "x" * 10001}
    )
    assert (await client.receive_json())["error"]["code"] == "invalid_format"


async def test_agents_cannot_change_instructions(hass, bank_entry, hass_admin_user):
    from homeassistant.core import Context
    from homeassistant.helpers import llm

    from custom_components.enablebanking.llm_api import API_ID, async_setup_llm_api

    async_setup_llm_api(hass)
    instance = await llm.async_get_api(
        hass,
        API_ID,
        llm.LLMContext(
            platform="mcp_server",
            context=Context(user_id=hass_admin_user.id),
            language="da",
            assistant="conversation",
            device_id=None,
        ),
    )
    names = [tool.name for tool in instance.tools]
    assert names[0] == "bank_statements_get_instructions"
    assert not any("instruction" in n and n != "bank_statements_get_instructions" for n in names)
    assert "bank_statements_get_instructions" in instance.api_prompt


async def test_instructions_ws_requires_admin(hass, hass_ws_client, hass_admin_user, bank_entry):
    hass_admin_user.groups = []
    client = await hass_ws_client(hass)
    await client.send_json(
        {"id": 1, "type": "enablebanking/statement/instructions/set", "text": "x"}
    )
    assert (await client.receive_json())["error"]["code"] == "unauthorized"


async def test_agents_change_instructions_only_when_allowed(
    hass, hass_ws_client, bank_entry, hass_admin_user
):
    from homeassistant.core import Context
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.helpers import llm

    from custom_components.enablebanking.llm_api import API_ID, SetInstructionsTool

    async def tool_names():
        instance = await llm.async_get_api(
            hass,
            API_ID,
            llm.LLMContext(
                platform="mcp_server",
                context=Context(user_id=hass_admin_user.id),
                language="da",
                assistant="conversation",
                device_id=None,
            ),
        )
        return [t.name for t in instance.tools]

    client = await hass_ws_client(hass)
    await client.send_json(
        {"id": 1, "type": "enablebanking/statement/instructions/set", "text": "Version 1"}
    )
    assert (await client.receive_json())["result"]["updated_by"] == "user"

    # Off by default: the agent does not even get the tool, and a direct call is refused.
    await _call(hass, "bank_statements_get_instructions", {}, hass_admin_user.id)
    assert "bank_statements_set_instructions" not in await tool_names()
    tool = SetInstructionsTool()
    with pytest.raises(HomeAssistantError, match="not allowed"):
        await tool.async_call(
            hass,
            llm.ToolInput(tool_name=tool.name, tool_args={"text": "hacked"}),
            llm.LLMContext(
                platform="mcp_server",
                context=Context(),
                language="da",
                assistant="conversation",
                device_id=None,
            ),
        )

    await client.send_json(
        {"id": 2, "type": "enablebanking/statement/instructions/set", "allow_agent_edit": True}
    )
    state = (await client.receive_json())["result"]
    assert state["allow_agent_edit"] is True and state["text"] == "Version 1"
    assert "bank_statements_set_instructions" in await tool_names()

    changed = await _call(
        hass, "bank_statements_set_instructions", {"text": "Version 2"}, hass_admin_user.id
    )
    assert changed.data["previous"] == "Version 1"
    read = await _call(hass, "bank_statements_get_instructions", {}, hass_admin_user.id)
    assert read.data["instructions"] == "Version 2"
    assert read.data["last_changed_by"] == "agent"

    await client.send_json({"id": 3, "type": "enablebanking/statement/instructions"})
    state = (await client.receive_json())["result"]
    assert state["updated_by"] == "agent" and state["has_previous"] is True

    await client.send_json(
        {"id": 4, "type": "enablebanking/statement/instructions/set", "restore_previous": True}
    )
    state = (await client.receive_json())["result"]
    assert state["text"] == "Version 1" and state["updated_by"] == "user"


async def test_instruction_history_is_capped_and_survives_reload(hass):
    from custom_components.enablebanking.agent_instructions import AgentInstructions

    instructions = AgentInstructions(hass)
    for n in range(15):
        await instructions.async_set(f"v{n}")
    assert len(instructions.history) == 10
    assert instructions.history[-1]["text"] == "v13"
    reloaded = AgentInstructions(hass)
    await reloaded.async_load()
    assert reloaded.text == "v14" and len(reloaded.history) == 10
    assert reloaded.allow_agent_edit is False


async def test_llm_api_requires_an_administrator(hass, bank_entry, hass_read_only_user):
    """Home Assistant refuses others; an integration that checks the user can pass tools on."""
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized
    from homeassistant.helpers import llm

    from custom_components.enablebanking import llm_api

    if not llm_api._API_REQUIRES_ADMIN:
        pytest.skip("this Home Assistant cannot require it")
    for user_id in (hass_read_only_user.id, None):
        with pytest.raises(Unauthorized):
            await _call(hass, "bank_statements_list_accounts", {}, user_id)
    context = llm.LLMContext("test", Context(user_id=hass_read_only_user.id), "en", None, None)
    instance = await llm_api.BankStatementsAPI(hass).async_get_api_instance(context)
    tool = next(t for t in instance.tools if t.name == "bank_statements_list_accounts")
    result = await tool.async_call(hass, llm.ToolInput(tool.name, {}), context)
    assert result.data["accounts"]


async def test_users_chosen_in_an_earlier_version_are_dropped(hass):
    from custom_components.enablebanking.agent_instructions import AgentInstructions

    instructions = AgentInstructions(hass)
    await instructions._store.async_save({**instructions._state(), "text": "Hi", "users": ["x"]})
    await instructions.async_load()
    assert instructions.text == "Hi"
    await instructions.async_set("Hello")
    assert "users" not in await instructions._store.async_load()
