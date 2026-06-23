"""Calendar platform for the RCS Online-Bestellsystem integration.

Each day is classified into one of four mutually exclusive states so they are
distinguishable on the calendar (spec §8): booked, bookable-but-unbooked,
dismissed, or no-booking-possible.
"""

from datetime import date, datetime, timedelta
from typing import override

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import DayInfo, format_dish
from .coordinator import RcsObsConfigEntry, RcsObsDataUpdateCoordinator
from .entity import RcsObsEntity

PARALLEL_UPDATES = 0

STATE_BOOKED = "booked"
STATE_BOOKABLE = "bookable"
STATE_DISMISSED = "dismissed"
STATE_CLOSED = "closed"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RcsObsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the calendar platform."""
    async_add_entities([RcsObsCalendar(entry.runtime_data)])


class RcsObsCalendar(RcsObsEntity, CalendarEntity):
    """A calendar exposing the booking status of each day."""

    _attr_translation_key = "meals"
    _attr_name = None

    def __init__(self, coordinator: RcsObsDataUpdateCoordinator) -> None:
        """Initialise the calendar entity."""
        super().__init__(coordinator)
        self._attr_unique_id = coordinator.besteller_id

    def _classify(self, info: DayInfo, now: datetime) -> tuple[str, str] | None:
        """Return ``(summary, state)`` for a day, or ``None`` to skip it."""
        dismissed = self.coordinator.dismissed.dates
        if info.booked:
            dish = format_dish(info.booked_dish, title=True) or "Menü"
            return (f"Gebucht: {dish}", STATE_BOOKED)
        if info.day in dismissed:
            return ("Abgewählt", STATE_DISMISSED)
        if info.is_open(now):
            return ("Buchbar – noch nicht gebucht", STATE_BOOKABLE)
        if info.is_holiday or info.is_pause:
            return ("Keine Buchung möglich", STATE_CLOSED)
        if info.menus:
            return ("Bestellschluss vorbei", STATE_CLOSED)
        return None

    def _event_for_day(self, info: DayInfo, now: datetime) -> CalendarEvent | None:
        """Build an all-day calendar event for a day, if it has a state."""
        classified = self._classify(info, now)
        if classified is None:
            return None
        summary, state = classified
        menu_text = "\n".join(text for m in info.menus if (text := format_dish(m.text)))
        return CalendarEvent(
            summary=summary,
            start=info.day,
            end=info.day + timedelta(days=1),
            description=menu_text or None,
            uid=f"{self.coordinator.besteller_id}_{info.day.isoformat()}_{state}",
        )

    @property
    @override
    def event(self) -> CalendarEvent | None:
        """Return the next booked meal, else the next classified day."""
        if not self.available:
            return None
        now = dt_util.now()
        today = now.date()
        events = sorted(
            (
                (info, event)
                for info in self.coordinator.data.days.values()
                if info.day >= today
                and (event := self._event_for_day(info, now)) is not None
            ),
            key=lambda pair: pair[1].start,
        )
        booked = next((event for info, event in events if info.booked), None)
        return booked or (events[0][1] if events else None)

    @override
    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return classified days within the requested range."""
        now = dt_util.now()
        start: date = start_date.date()
        end: date = end_date.date()
        return [
            event
            for info in self.coordinator.data.days.values()
            if start <= info.day <= end
            and (event := self._event_for_day(info, now)) is not None
        ]
