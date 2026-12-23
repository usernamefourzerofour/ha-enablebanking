"""The user's standing instructions for AI agents using the Bank Statements tools.

Written by the user on the statement page and handed to agents by the
bank_statements_get_instructions tool. Agents may change them only when the user
has turned that on (``allow_agent_edit``, off by default): transaction texts come
from banks and shops, and an agent that rewrites its own instructions could be
steered by them. Every change keeps the previous version, and the page shows who
made the last change and can restore the one before.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import Any

from homeassistant.auth.models import User
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

INSTRUCTIONS_KEY = f"{DOMAIN}.agent_instructions"
MAX_INSTRUCTIONS_LENGTH = 10000
MAX_HISTORY = 10
BY_USER = "user"
BY_AGENT = "agent"
_DATA = f"{DOMAIN}_agent_instructions"


class AgentInstructions:
    """One block of free text, who changed it last, earlier versions and a switch."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, INSTRUCTIONS_KEY, private=True, atomic_writes=True
        )
        self.text = ""
        self.updated: str | None = None
        self.updated_by: str | None = None
        self.allow_agent_edit = False
        # Ids of the users who may use the tools without being administrator.
        self.users: list[str] = []
        # Earlier versions, newest last: {"text", "updated", "updated_by"}.
        self.history: list[dict[str, Any]] = []
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        data = await self._store.async_load()
        if data is None:
            return
        text = data.get("text")
        if not isinstance(text, str):
            raise ValueError("Invalid agent instructions")
        self.text = text
        self.updated = data.get("updated")
        self.updated_by = data.get("updated_by", BY_USER if text else None)
        self.allow_agent_edit = bool(data.get("allow_agent_edit", False))
        users = data.get("users", [])
        self.users = [u for u in users if isinstance(u, str)] if isinstance(users, list) else []
        history = data.get("history", [])
        self.history = (
            [h for h in history if isinstance(h, dict)] if isinstance(history, list) else []
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "updated": self.updated,
            "updated_by": self.updated_by,
            "allow_agent_edit": self.allow_agent_edit,
            "users": list(self.users),
            "has_previous": bool(self.history),
        }

    async def _save(self, state: dict[str, Any]) -> None:
        await self._store.async_save(state)
        reader: Store[dict[str, Any]] = Store(self._store.hass, 1, self._store.key)
        if await reader.async_load() != state:
            raise OSError("Agent instructions could not be persisted")

    def _state(self) -> dict[str, Any]:
        return deepcopy(
            {
                "text": self.text,
                "updated": self.updated,
                "updated_by": self.updated_by,
                "allow_agent_edit": self.allow_agent_edit,
                "users": self.users,
                "history": self.history,
            }
        )

    async def _commit(self, state: dict[str, Any]) -> None:
        await self._save(state)
        self.text = state["text"]
        self.updated = state["updated"]
        self.updated_by = state["updated_by"]
        self.allow_agent_edit = state["allow_agent_edit"]
        self.users = state["users"]
        self.history = state["history"]

    async def async_set(self, text: str, by: str = BY_USER) -> None:
        """Replace the text, keeping the old one in the history."""
        text = text.strip()
        if len(text) > MAX_INSTRUCTIONS_LENGTH:
            raise ValueError(f"Instructions can be at most {MAX_INSTRUCTIONS_LENGTH} characters")
        async with self._lock:
            if by == BY_AGENT and not self.allow_agent_edit:
                raise PermissionError("The user has not allowed agents to change instructions")
            state = self._state()
            if text == state["text"]:
                return
            if state["updated"] is not None:
                state["history"] = [
                    *state["history"],
                    {
                        "text": state["text"],
                        "updated": state["updated"],
                        "updated_by": state["updated_by"],
                    },
                ][-MAX_HISTORY:]
            state.update(text=text, updated=dt_util.utcnow().isoformat(), updated_by=by)
            await self._commit(state)

    async def async_restore_previous(self) -> None:
        """Go back one version (a user action from the page)."""
        async with self._lock:
            state = self._state()
            if not state["history"]:
                raise ValueError("There is no earlier version")
            previous = state["history"].pop()
            state.update(
                text=previous["text"],
                updated=dt_util.utcnow().isoformat(),
                updated_by=BY_USER,
            )
            await self._commit(state)

    def may_use(self, user: User | None) -> bool:
        """Administrators, and the users the owner has chosen for AI agents."""
        return user is not None and user.is_active and (user.is_admin or user.id in self.users)

    async def async_set_users(self, users: list[str]) -> None:
        """Choose who may use the tools besides administrators (never an agent's choice)."""
        async with self._lock:
            state = self._state()
            state["users"] = sorted(set(users))
            await self._commit(state)

    async def async_set_allow_agent_edit(self, allow: bool) -> None:
        async with self._lock:
            state = self._state()
            state["allow_agent_edit"] = bool(allow)
            await self._commit(state)


async def async_get_instructions(hass: HomeAssistant) -> AgentInstructions:
    """The shared, loaded instructions."""
    instructions: AgentInstructions | None = hass.data.get(_DATA)
    if instructions is None:
        instructions = AgentInstructions(hass)
        await instructions.async_load()
        instructions = hass.data.setdefault(_DATA, instructions)
    return instructions


async def async_user_options(hass: HomeAssistant) -> dict[str, str]:
    """The users who need permission, by id: all but administrators."""
    names = {
        user.id: user.name or user.id
        for user in await hass.auth.async_get_users()
        if user.is_active and not user.system_generated and not user.is_admin
    }
    return dict(sorted(names.items(), key=lambda item: item[1].casefold()))


async def async_panel_state(hass: HomeAssistant, instructions: AgentInstructions) -> dict[str, Any]:
    """What the panel shows: the instructions, and the users to choose between."""
    return {
        **instructions.as_dict(),
        "user_options": [
            {"id": user_id, "name": name}
            for user_id, name in (await async_user_options(hass)).items()
        ],
    }
