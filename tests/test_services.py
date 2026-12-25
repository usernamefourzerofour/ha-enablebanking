"""Real HA service registration, permissions, filtering, and reload safety."""

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import OptionsFlowWithReload
from homeassistant.core import Context
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.enablebanking import async_remove_entry, async_unload_entry
from custom_components.enablebanking.config_flow import EnableBankingConfigFlow
from custom_components.enablebanking.coordinator import EnableBankingCoordinator
from custom_components.enablebanking.errors import EnableBankingAuthenticationError
from custom_components.enablebanking.models import BalancesResult
from custom_components.enablebanking.services import register_transaction_service
from custom_components.enablebanking.transaction_services import async_register_transaction_services
from custom_components.enablebanking.transactions import (
    CONF_HISTORY_DAYS,
    CONF_KEEP_ON_REMOVE,
    CONF_TRANSACTIONS,
    TransactionArchive,
)

NOW = datetime(2026, 10, 3, 12, tzinfo=UTC)


@pytest.fixture
def bank_entry(hass):
    entry = MockConfigEntry(domain="enablebanking", data={}, options={CONF_TRANSACTIONS: True})
    entry.add_to_hass(hass)
    bank = MagicMock()
    bank.current_accounts = {"stable-account": "uid"}
    bank.async_get_transactions_complete = AsyncMock(
        return_value=[
            {
                "entry_reference": "known",
                "status": "BOOK",
                "booking_date": "2026-10-02",
                "transaction_amount": {"amount": "42.50", "currency": "DKK"},
                "credit_debit_indicator": "DBIT",
            }
        ]
    )
    coordinator = EnableBankingCoordinator(hass, entry, bank)
    entry.runtime_data = coordinator
    async_register_transaction_services(hass)
    return entry


def request(entry, **extra):
    return {
        "config_entry_id": entry.entry_id,
        "date_from": "2026-10-01",
        "date_to": "2026-10-03",
        **extra,
    }


async def test_query_export_and_no_extra_bank_calls(hass, bank_entry, tmp_path):
    coordinator = bank_entry.runtime_data
    await coordinator.transactions.async_sync(coordinator.client, NOW)
    result = await hass.services.async_call(
        "enablebanking",
        "get_archived_transactions",
        request(bank_entry, limit=1),
        blocking=True,
        return_response=True,
    )
    assert result["count"] == 1
    assert result["transactions"][0]["amount"] == "-42.50"
    assert result["next_offset"] is None
    hass.config.config_dir = str(tmp_path)
    with patch(
        "custom_components.enablebanking.transaction_services.dt_util.utcnow", return_value=NOW
    ):
        exported = await hass.services.async_call(
            "enablebanking",
            "export_transactions",
            request(bank_entry),
            blocking=True,
            return_response=True,
        )
    assert exported["count"] == 1
    assert Path(exported["path"]).is_file()
    assert "transactions" not in exported
    assert coordinator.client.async_get_transactions_complete.await_count == 1


async def test_stale_export_requires_explicit_override(hass, bank_entry, tmp_path):
    coordinator = bank_entry.runtime_data
    await coordinator.transactions.async_sync(coordinator.client, NOW)
    hass.config.config_dir = str(tmp_path)
    later = datetime(2026, 10, 10, 12, tzinfo=UTC)
    with patch(
        "custom_components.enablebanking.transaction_services.dt_util.utcnow", return_value=later
    ):
        with pytest.raises(ServiceValidationError, match="stale"):
            await hass.services.async_call(
                "enablebanking",
                "export_transactions",
                request(bank_entry),
                blocking=True,
                return_response=True,
            )
        result = await hass.services.async_call(
            "enablebanking",
            "export_transactions",
            request(bank_entry, allow_stale=True),
            blocking=True,
            return_response=True,
        )
    assert result["accounts"]["stable-account"]["stale"]


async def test_invalid_dates_and_unknown_accounts(hass, bank_entry):
    coordinator = bank_entry.runtime_data
    await coordinator.transactions.async_sync(coordinator.client, NOW)
    for args in ({"date_from": "2026-11-01"}, {"account_id": "wrong"}):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                "enablebanking",
                "get_archived_transactions",
                request(bank_entry, **args),
                blocking=True,
                return_response=True,
            )


async def test_non_admin_cannot_read_or_export(hass, bank_entry, hass_read_only_user):
    for name in ("get_archived_transactions", "export_transactions"):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                "enablebanking",
                name,
                request(bank_entry),
                blocking=True,
                return_response=True,
                context=Context(user_id=hass_read_only_user.id),
            )


async def test_live_query_is_admin_only(hass, bank_entry, hass_read_only_user, hass_admin_user):
    register_transaction_service(hass)
    call = ("enablebanking", "get_transactions", {"entity_id": "sensor.balance"})
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            *call,
            blocking=True,
            return_response=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    # An administrator, and Home Assistant itself, get past the check: the
    # refusal is about the sensor, which does not exist here.
    for context in (Context(user_id=hass_admin_user.id), Context()):
        with pytest.raises(ServiceValidationError, match="not an Enable Banking balance sensor"):
            await hass.services.async_call(
                *call, blocking=True, return_response=True, context=context
            )
    bank_entry.runtime_data.client.async_get_transactions.assert_not_called()


async def test_unload_removes_services_last_entry_and_remove_deletes_archive(hass, bank_entry):
    coordinator = bank_entry.runtime_data
    await coordinator.transactions.async_sync(coordinator.client, NOW)
    with patch.object(hass.config_entries, "async_unload_platforms", return_value=True):
        assert await async_unload_entry(hass, bank_entry)
    assert not hass.services.has_service("enablebanking", "get_archived_transactions")
    await async_remove_entry(hass, bank_entry)
    restored = TransactionArchive(hass, bank_entry.entry_id)
    await restored.async_load()
    assert restored.accounts == {}


async def test_options_exposes_opt_in(hass, bank_entry):
    flow = EnableBankingConfigFlow.async_get_options_flow(bank_entry)
    assert isinstance(flow, OptionsFlowWithReload)
    flow.hass = hass
    flow.handler = bank_entry.entry_id
    form = await flow.async_step_init()
    assert form["type"] == "form"
    saved = await flow.async_step_init({CONF_TRANSACTIONS: False})
    assert saved["data"] == {
        CONF_TRANSACTIONS: False,
        CONF_HISTORY_DAYS: 3650,
        CONF_KEEP_ON_REMOVE: True,
    }
    saved = await flow.async_step_init(
        {CONF_TRANSACTIONS: True, CONF_HISTORY_DAYS: 90.0, CONF_KEEP_ON_REMOVE: False}
    )
    assert saved["data"][CONF_HISTORY_DAYS] == 90


async def test_coordinator_opt_out_and_transaction_auth_failure(hass, bank_entry):
    coordinator = bank_entry.runtime_data
    coordinator.client.async_get_all_balances = AsyncMock(return_value=BalancesResult())
    with (
        patch.object(coordinator, "_save_cache", new_callable=AsyncMock),
        patch.object(coordinator.transactions, "async_sync", new_callable=AsyncMock) as sync,
    ):
        hass.config_entries.async_update_entry(bank_entry, options={CONF_TRANSACTIONS: False})
        await coordinator._async_update_data()
        sync.assert_not_awaited()
        hass.config_entries.async_update_entry(bank_entry, options={CONF_TRANSACTIONS: True})
        sync.side_effect = EnableBankingAuthenticationError("expired")
        with patch.object(type(bank_entry), "async_start_reauth") as reauth:
            data = await coordinator._async_update_data()
            # Balances just worked with this consent: no reauthorisation.
            reauth.assert_not_called()
        assert data.accounts == {}
