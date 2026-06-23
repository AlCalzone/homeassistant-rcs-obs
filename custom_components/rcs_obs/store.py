"""Local storage of dismissed bookable days.

The integration is read-only towards RCS-OBS; "dismissing" a bookable day (e.g.
the child will not attend) is purely local state so it stops triggering
reminders. One store file per config entry.
"""

from datetime import date

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORAGE_VERSION = 1


class DismissedDaysStore:
    """Persisted set of dismissed days for a single child."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialise the store for a config entry."""
        self._store: Store[dict[str, list[str]]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}_dismissed"
        )
        self._dates: set[date] = set()
        self._frozen: frozenset[date] | None = None

    @property
    def dates(self) -> frozenset[date]:
        """Currently dismissed days (immutable snapshot, cached between edits)."""
        if self._frozen is None:
            self._frozen = frozenset(self._dates)
        return self._frozen

    async def async_load(self) -> None:
        """Load dismissed days from disk."""
        data = await self._store.async_load()
        if data:
            self._dates = {
                day for raw in data.get("dates", []) if (day := _parse(raw)) is not None
            }
            self._frozen = None

    async def async_add(self, day: date) -> bool:
        """Dismiss a day; return ``True`` if it was newly added."""
        if day in self._dates:
            return False
        self._dates.add(day)
        self._frozen = None
        await self._async_save()
        return True

    async def async_remove(self, day: date) -> bool:
        """Restore a dismissed day; return ``True`` if it was present."""
        if day not in self._dates:
            return False
        self._dates.discard(day)
        self._frozen = None
        await self._async_save()
        return True

    async def async_purge_before(self, day: date) -> None:
        """Drop dismissals for days now in the past."""
        if stale := {d for d in self._dates if d < day}:
            self._dates -= stale
            self._frozen = None
            await self._async_save()

    async def async_remove_storage(self) -> None:
        """Delete the store file (on config entry removal)."""
        await self._store.async_remove()

    async def _async_save(self) -> None:
        await self._store.async_save(
            {"dates": sorted(d.isoformat() for d in self._dates)}
        )


def _parse(raw: str) -> date | None:
    try:
        return date.fromisoformat(raw)
    except ValueError, TypeError:
        return None
