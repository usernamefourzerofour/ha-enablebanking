"""Repair flows that open the bank re-authorisation or consent renewal."""

from __future__ import annotations

from homeassistant.components.repairs import FlowType, RepairsFlow, RepairsFlowResult
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_RECONFIGURE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

try:
    import probatio as vol
except ImportError:
    import voluptuous as vol  # type: ignore[no-redef]

from .const import DOMAIN


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create the fix flow for a consent issue."""
    return ConsentRepairFlow(data or {})


class ConsentRepairFlow(RepairsFlow):
    """Open the existing reauth or reconfigure flow for this bank."""

    def __init__(self, data: dict[str, str | int | float | None]) -> None:
        self._data = data

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        """Explain the repair, then hand off to the config flow."""
        if user_input is None:
            return self.async_show_form(
                step_id="confirm",
                data_schema=vol.Schema({}),
                description_placeholders=self._placeholders(),
            )
        return await self._async_open_config_flow()

    def _placeholders(self) -> dict[str, str]:
        issue_id = self.context.get("issue_id") if self.context else None
        if not isinstance(issue_id, str):
            return {}
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, issue_id)
        if issue is None or not issue.translation_placeholders:
            return {}
        return dict(issue.translation_placeholders)

    async def _async_open_config_flow(self) -> RepairsFlowResult:
        """Hand off to the config flow that actually talks to the bank."""
        entry_id = self._data.get("entry_id")
        action = self._data.get("action")
        if not isinstance(entry_id, str) or not entry_id:
            return self.async_abort(reason="entry_removed")
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None:
            return self.async_abort(reason="entry_removed")

        source = SOURCE_RECONFIGURE if action == "reconfigure" else SOURCE_REAUTH
        active = next(iter(entry.async_get_active_flows(self.hass, {source})), None)
        if active is not None:
            flow_id = active["flow_id"]
        else:
            result = await self.hass.config_entries.flow.async_init(
                DOMAIN,
                context={
                    "source": source,
                    "entry_id": entry.entry_id,
                    "title_placeholders": {"name": entry.title},
                },
                data=dict(entry.data),
            )
            flow_id = result["flow_id"]
        reason = "continue_reconfigure" if source == SOURCE_RECONFIGURE else "continue_reauth"
        return self.async_abort(
            reason=reason,
            next_flow=(FlowType.CONFIG_FLOW, flow_id),
        )
