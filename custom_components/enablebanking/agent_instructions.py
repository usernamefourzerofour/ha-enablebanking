"""The user's standing instructions for AI agents using the Bank Statements tools.

Written by the user on the statement page and handed to agents by the
bank_statements_get_instructions tool. Agents cannot change them: transaction
texts come from banks and shops, and an agent that could rewrite its own
instructions could be steered by them.
"""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

INSTRUCTIONS_KEY = f"{DOMAIN}.agent_instructions"
MAX_INSTRUCTIONS_LENGTH = 4000
_DATA = f"{DOMAIN}_agent_instructions"


class AgentInstructions:
    """One block of free text plus when it was last changed."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, INSTRUCTIONS_KEY, private=True, atomic_writes=True
        )
        self.text = ""
        self.updated: str | None = None
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        data = await self._store.async_load()
        if data is not None:
            text = data.get("text")
            if not isinstance(text, str):
                raise ValueError("Invalid agent instructions")
            self.text = text
            self.updated = data.get("updated")

    async def async_set(self, text: str) -> None:
        text = text.strip()
        if len(text) > MAX_INSTRUCTIONS_LENGTH:
            raise ValueError(f"Instructions can be at most {MAX_INSTRUCTIONS_LENGTH} characters")
        async with self._lock:
            updated = dt_util.utcnow().isoformat()
            snapshot = {"text": text, "updated": updated}
            await self._store.async_save(snapshot)
            reader: Store[dict[str, Any]] = Store(self._store.hass, 1, self._store.key)
            if await reader.async_load() != snapshot:
                raise OSError("Agent instructions could not be persisted")
            self.text, self.updated = text, updated


async def async_get_instructions(hass: HomeAssistant) -> AgentInstructions:
    """The shared, loaded instructions."""
    instructions: AgentInstructions | None = hass.data.get(_DATA)
    if instructions is None:
        instructions = AgentInstructions(hass)
        await instructions.async_load()
        instructions = hass.data.setdefault(_DATA, instructions)
    return instructions
