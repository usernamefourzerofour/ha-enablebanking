"""The user's own notes on archived transactions.

Kept in their own store, keyed by the stable account id and the archive's
record id, so a sync never touches them and they outlive a removed and re-added
bank entry just like the kept history does.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

NOTES_KEY = f"{DOMAIN}.notes"
MAX_NOTE_LENGTH = 500
_DATA = f"{DOMAIN}_notes"


class TransactionNotes:
    """Notes per stable account id and record id."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, NOTES_KEY, private=True, atomic_writes=True
        )
        self.notes: dict[str, dict[str, dict[str, str]]] = {}
        self.lock = asyncio.Lock()

    async def async_load(self) -> None:
        data = await self._store.async_load()
        if data is not None:
            if not isinstance(data.get("notes"), dict):
                raise ValueError("Invalid transaction notes")
            self.notes = data["notes"]

    async def _save(self) -> None:
        snapshot = deepcopy({"notes": self.notes})
        await self._store.async_save(snapshot)
        reader: Store[dict[str, Any]] = Store(self._store.hass, 1, self._store.key)
        if await reader.async_load() != snapshot:
            raise OSError("Transaction notes could not be persisted")

    def for_account(self, stable_id: str) -> dict[str, str]:
        """Record id -> note text for one account."""
        return {key: value["text"] for key, value in self.notes.get(stable_id, {}).items()}

    async def async_set(self, stable_id: str, record_id: str, text: str) -> None:
        """Save a note, or remove it when ``text`` is blank."""
        text = text.strip()
        if len(text) > MAX_NOTE_LENGTH:
            raise ValueError(f"A note can be at most {MAX_NOTE_LENGTH} characters")
        async with self.lock:
            previous = deepcopy(self.notes)
            account = self.notes.setdefault(stable_id, {})
            if text:
                account[record_id] = {"text": text, "updated": dt_util.utcnow().isoformat()}
            else:
                account.pop(record_id, None)
                if not account:
                    self.notes.pop(stable_id, None)
            try:
                await self._save()
            except Exception:
                self.notes = previous
                raise

    async def async_remove_accounts(self, stable_ids: set[str]) -> None:
        """Forget every note of these accounts (the user deleted their history)."""
        async with self.lock:
            if not stable_ids.intersection(self.notes):
                return
            for stable_id in stable_ids:
                self.notes.pop(stable_id, None)
            await self._save()


async def async_get_notes(hass: HomeAssistant) -> TransactionNotes:
    """The shared, loaded notes store."""
    notes: TransactionNotes | None = hass.data.get(_DATA)
    if notes is None:
        notes = TransactionNotes(hass)
        await notes.async_load()
        # Another caller may have loaded it while this one waited for the disk.
        notes = hass.data.setdefault(_DATA, notes)
    return notes
