"""Repair flows: bank consent (reauth/renew) and accounts that stop updating."""

from __future__ import annotations

from typing import Any

from homeassistant import data_entry_flow
from homeassistant.components.repairs import FlowType, RepairsFlow, RepairsFlowResult
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_RECONFIGURE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

try:
    import probatio as vol
except ImportError:
    import voluptuous as vol  # type: ignore[no-redef]

from .const import DOMAIN


class RelinkRepairFlow(RepairsFlow):
    """Explain the failing account, then hand over to the reconfigure flow."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    async def async_step_init(
        self, user_input: dict[str, str] | None = None
    ) -> data_entry_flow.FlowResult[Any, Any]:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> data_entry_flow.FlowResult[Any, Any]:
        if user_input is None:
            issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
            return self.async_show_form(
                step_id="confirm",
                data_schema=vol.Schema({}),
                description_placeholders=issue.translation_placeholders if issue else None,
            )

        # Always abort rather than create an entry: finishing the flow would
        # delete the issue, even if the user then abandons the bank link. The
        # coordinator deletes it once the account works or has been relinked.
        if self.hass.config_entries.async_get_entry(self._entry_id) is None:
            return self.async_abort(reason="entry_not_found")
        flow = await self.hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_RECONFIGURE, "entry_id": self._entry_id},
        )
        return self.async_abort(
            reason="reconfigure",
            next_flow=(FlowType.CONFIG_FLOW, flow["flow_id"]),
        )


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Consent issues carry an ``action``; a failing account's issue does not."""
    if (data or {}).get("action"):
        return ConsentRepairFlow(data or {})
    return RelinkRepairFlow(str((data or {}).get("entry_id", "")))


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
