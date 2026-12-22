"""Enable Banking integration for Home Assistant."""

from __future__ import annotations

import logging
import random
from datetime import datetime

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.loader import async_get_integration

from .api import EnableBankingClient
from .const import CONF_JWT, CONF_SESSION_ID, DOMAIN, STARTUP_JITTER_SECONDS
from .coordinator import (
    EnableBankingConfigEntry,
    EnableBankingCoordinator,
    async_poll_coordinator,
    consume_poll_on_setup,
    dismiss_entry_prompts,
)
from .llm_api import async_remove_llm_api, async_setup_llm_api
from .notes import async_get_notes
from .services import SERVICE_GET_TRANSACTIONS, register_transaction_service
from .statement import async_remove_panel, async_setup_panel
from .transaction_services import SERVICES, async_register_transaction_services
from .transactions import CONF_KEEP_ON_REMOVE, TransactionArchive

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BUTTON]

SERVICE_REFRESH = "refresh"


def _register_services(hass: HomeAssistant) -> None:
    """Register the domain-wide ``enablebanking.refresh`` service once.

    Forces an immediate balance poll for every configured entry > handy for
    debugging (you don't need an existing sensor to trigger it) and still
    subject to the bank's PSD2 rate limit.
    """
    if hass.services.has_service(DOMAIN, SERVICE_REFRESH):
        return

    async def _handle_refresh(_call: ServiceCall) -> None:
        entries: list[EnableBankingConfigEntry] = hass.config_entries.async_entries(DOMAIN)
        for entry in entries:
            coordinator = getattr(entry, "runtime_data", None)
            if isinstance(coordinator, EnableBankingCoordinator):
                await async_poll_coordinator(coordinator)

    hass.services.async_register(DOMAIN, SERVICE_REFRESH, _handle_refresh)
    register_transaction_service(hass)


async def async_setup_entry(hass: HomeAssistant, entry: EnableBankingConfigEntry) -> bool:
    """Set up Enable Banking from a config entry.

    Startup flow:
    1. Build client + coordinator.
    2. Hydrate coordinator from disk cache > sensors come up showing their
       last known balance, zero API calls.
    3. Forward platforms.
    4. Register scheduled polls at POLL_HOURS (10/14/18/22 local) with
       per-entry minute jitter.
    5. If the cache is older than the most recent scheduled slot that has
       already passed, trigger one catch-up refresh (with 0-60 s jitter to
       stagger multiple entries). Otherwise do nothing > the next scheduled
       poll handles it.
    """
    http = async_get_clientsession(hass)
    client = EnableBankingClient(
        http,
        jwt=entry.data[CONF_JWT],
        session_id=entry.data[CONF_SESSION_ID],
    )

    coordinator = EnableBankingCoordinator(hass, entry, client)
    await coordinator.async_load_cache()
    entry.runtime_data = coordinator

    _register_services(hass)
    async_register_transaction_services(hass)
    integration = await async_get_integration(hass, DOMAIN)
    await async_setup_panel(hass, str(integration.version))
    async_setup_llm_api(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Register the four daily scheduled polls.
    for unsub in coordinator.register_scheduled_polls():
        entry.async_on_unload(unsub)

    # A restart with a stored consent failure should nag before the poll.
    await coordinator.async_notice_stored_consent()

    # Poll immediately after re-authentication. Otherwise poll when a scheduled
    # slot was missed or the cached balances are already stale, unless every
    # account is still inside a PSD2 back-off. The poll is enablebanking.refresh.
    forced = consume_poll_on_setup(hass, entry.entry_id)
    if forced:
        coordinator.clear_rate_limits()
    if forced or coordinator.needs_setup_poll():
        delay = 0.0 if forced else random.uniform(0, STARTUP_JITTER_SECONDS)
        _LOGGER.debug(
            "Refresh for entry %s scheduled in %.0f s (last_refresh=%s, forced=%s)",
            entry.entry_id,
            delay,
            coordinator.last_refresh,
            forced,
        )

        async def _catchup(_now: datetime) -> None:
            await async_poll_coordinator(coordinator)

        entry.async_on_unload(async_call_later(hass, delay, _catchup))
    else:
        _LOGGER.debug(
            "Cache for entry %s is fresh (last_refresh=%s); waiting for next scheduled slot",
            entry.entry_id,
            coordinator.last_refresh,
        )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: EnableBankingConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry.runtime_data.delete_issues()
        del entry.runtime_data
        if not any(
            getattr(other, "runtime_data", None) is not None
            for other in hass.config_entries.async_entries(DOMAIN)
        ):
            for service in (SERVICE_REFRESH, SERVICE_GET_TRANSACTIONS, *SERVICES):
                if hass.services.has_service(DOMAIN, service):
                    hass.services.async_remove(DOMAIN, service)
            async_remove_panel(hass)
            async_remove_llm_api(hass)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: EnableBankingConfigEntry) -> None:
    """Keep the bank's transaction history, or delete it when the user opted out.

    Kept history moves to ``.storage/enablebanking.transactions_retained`` and is
    picked up again when the same bank account is added back. CSV exports are
    never touched.
    """
    dismiss_entry_prompts(hass, entry.entry_id)
    archive = TransactionArchive(hass, entry.entry_id)
    if entry.options.get(CONF_KEEP_ON_REMOVE, True):
        await archive.async_retain()
    else:
        # The user chose to delete the history with the bank: their notes on it go too.
        await archive.async_load()
        notes = await async_get_notes(hass)
        await notes.async_remove_accounts(set(archive.accounts))
        await archive.async_remove()
