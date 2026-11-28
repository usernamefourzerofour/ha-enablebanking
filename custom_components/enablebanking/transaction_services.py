"""Admin-only actions to query and export the local transaction archive."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import EnableBankingCoordinator
from .transactions import render_csv, write_csv

# Same import dance as config_flow.py: probatio from HA 2026.9, voluptuous before.
try:
    import probatio as vol
except ImportError:
    import voluptuous as vol  # type: ignore[no-redef]

SERVICES = ("get_archived_transactions", "export_transactions")
_BASE_SCHEMA = {
    vol.Required("config_entry_id"): cv.string,
    vol.Required("date_from"): cv.date,
    vol.Required("date_to"): cv.date,
    vol.Optional("account_id"): cv.string,
    vol.Optional("include_pending", default=False): cv.boolean,
}


@callback
def async_register_transaction_services(hass: HomeAssistant) -> None:
    """Register once; entries are resolved at call time, so reloads are safe."""
    if hass.services.has_service(DOMAIN, SERVICES[0]):
        return

    async def handle(call: ServiceCall) -> dict[str, Any]:
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError("Select an Enable Banking config entry")
        coordinator = getattr(entry, "runtime_data", None)
        if not isinstance(coordinator, EnableBankingCoordinator):
            raise ServiceValidationError("The selected bank integration is not loaded")
        try:
            result = coordinator.transactions.query(
                call.data["date_from"],
                call.data["date_to"],
                call.data.get("account_id"),
                call.data["include_pending"],
            )
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        now = dt_util.utcnow()
        for status in result["accounts"].values():
            last = dt_util.parse_datetime(status["transactions_last_sync"] or "")
            status["stale"] = last is None or now - last > timedelta(hours=48)

        if call.service == "get_archived_transactions":
            offset = call.data["offset"]
            limit = call.data["limit"]
            total = result["count"]
            result["transactions"] = result["transactions"][offset : offset + limit]
            result["next_offset"] = offset + limit if offset + limit < total else None
            return result

        if not call.data["allow_stale"] and any(
            status["stale"] or status["transactions_last_error"] or not status["range_requested"]
            for status in result["accounts"].values()
        ):
            raise ServiceValidationError(
                "Transactions are stale, failed to sync, or the requested range has not been "
                "fetched. Check get_archived_transactions, or explicitly set allow_stale: true."
            )
        try:
            content = render_csv(result.pop("transactions"))
            result["path"] = await hass.async_add_executor_job(
                write_csv, hass.config.config_dir, content
            )
        except (OSError, ValueError) as err:
            raise ServiceValidationError("Could not write the transaction export") from err
        return result

    async_register_admin_service(
        hass,
        DOMAIN,
        "get_archived_transactions",
        handle,
        schema=vol.Schema(
            {
                **_BASE_SCHEMA,
                vol.Optional("offset", default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
                vol.Optional("limit", default=100): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=1000)
                ),
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "export_transactions",
        handle,
        schema=vol.Schema({**_BASE_SCHEMA, vol.Optional("allow_stale", default=False): cv.boolean}),
        supports_response=SupportsResponse.ONLY,
    )
