"""Refresh button for one Enable Banking config entry.

Pressing it runs the same poll as the ``enablebanking.refresh`` service,
for this bank only. It still counts against the PSD2 rate limit.
"""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import (
    EnableBankingConfigEntry,
    EnableBankingCoordinator,
    async_poll_coordinator,
)
from .entity import bank_device_info

REFRESH_BUTTON = ButtonEntityDescription(
    key="refresh",
    translation_key="refresh",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EnableBankingConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add one refresh button on the bank device."""
    async_add_entities([EnableBankingRefreshButton(entry.runtime_data)])


class EnableBankingRefreshButton(CoordinatorEntity[EnableBankingCoordinator], ButtonEntity):
    """Button that polls this bank the same way ``enablebanking.refresh`` does."""

    _attr_has_entity_name = True
    entity_description = REFRESH_BUTTON

    def __init__(self, coordinator: EnableBankingCoordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_refresh"
        self._attr_device_info = bank_device_info(entry)
        self._attr_icon = "mdi:refresh"

    async def async_press(self) -> None:
        """Poll this bank now."""
        await async_poll_coordinator(self.coordinator)
