"""DataUpdateCoordinator for the RCS Online-Bestellsystem integration."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import random
from typing import override

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import DayInfo, RcsObsAuthError, RcsObsClient, RcsObsError
from .const import (
    CONF_API_URL,
    CONF_BESTELLER_ID,
    CONF_CLIENT,
    CONF_LOGIN,
    CONF_MANDANT_ID,
    DEFAULT_CLIENT,
    DOMAIN,
    LOGGER,
    POLL_WINDOW_END_HOUR,
    POLL_WINDOW_START_HOUR,
    QUERY_DAYS_AHEAD,
)
from .store import DismissedDaysStore

type RcsObsConfigEntry = ConfigEntry[RcsObsDataUpdateCoordinator]


@dataclass(slots=True)
class RcsObsData:
    """Coordinator payload: balance plus the merged per-day view."""

    balance: float
    besteller_id: str
    eater_name: str | None
    facility: str | None
    group: str | None
    domain: str | None
    days: dict[date, DayInfo]


class RcsObsDataUpdateCoordinator(DataUpdateCoordinator[RcsObsData]):
    """Polls once per day at a random time within a night window."""

    config_entry: RcsObsConfigEntry

    def __init__(self, hass: HomeAssistant, config_entry: RcsObsConfigEntry) -> None:
        """Initialise the coordinator from a config entry."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            # No fixed interval: each run schedules the next nightly point itself.
            update_interval=None,
        )
        data = config_entry.data
        self.besteller_id: str = data[CONF_BESTELLER_ID]
        self.client = RcsObsClient(
            session=async_get_clientsession(hass),
            api_url=data[CONF_API_URL],
            mandant_id=data[CONF_MANDANT_ID],
            login=data[CONF_LOGIN],
            password=data[CONF_PASSWORD],
            client=data.get(CONF_CLIENT, DEFAULT_CLIENT),
        )
        self.dismissed = DismissedDaysStore(hass, config_entry.entry_id)
        self._unsub_schedule: CALLBACK_TYPE | None = None

    @override
    async def _async_setup(self) -> None:
        """Load persisted local state before the first refresh."""
        await self.dismissed.async_load()

    @override
    async def _async_update_data(self) -> RcsObsData:
        """Log in fresh, fetch bookings + meal plan, schedule the next run."""
        try:
            login = await self.client.login()
            von, bis = self._query_range(*await self.client.get_orderable_window())
            # Use the fresh login's bestellerId — it is exactly the key the
            # data responses use, even if the stored one drifted.
            days = await self.client.get_days(login.besteller_id, von, bis)
        except RcsObsAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except RcsObsError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        await self.dismissed.async_purge_before(dt_util.now().date())
        self._schedule_next_refresh()
        return RcsObsData(
            balance=login.guthaben,
            besteller_id=login.besteller_id,
            eater_name=login.eater_name,
            facility=login.facility,
            group=login.group,
            domain=login.domain,
            days=days,
        )

    def _query_range(
        self, window_von: date | None, window_bis: date | None
    ) -> tuple[date, date]:
        """Clamp the configured look-ahead to the orderable window."""
        today = dt_util.now().date()
        von = max(window_von or today, today)
        bis = today + timedelta(days=QUERY_DAYS_AHEAD)
        if window_bis:
            bis = min(bis, window_bis)
        return (von, max(von, bis))

    @callback
    def _schedule_next_refresh(self) -> None:
        """Schedule the next refresh at a random time in the night window."""
        if self._unsub_schedule is not None:
            self._unsub_schedule()
        self._unsub_schedule = async_track_point_in_time(
            self.hass, self._handle_scheduled_refresh, self._next_run_time()
        )

    def _next_run_time(self) -> datetime:
        """Pick a random datetime inside the next night window."""
        now = dt_util.now()
        minutes = random.randint(
            0, (POLL_WINDOW_END_HOUR - POLL_WINDOW_START_HOUR) * 60 - 1
        )
        run = datetime.combine(
            now.date(), time(POLL_WINDOW_START_HOUR), tzinfo=now.tzinfo
        ) + timedelta(minutes=minutes)
        if run <= now:
            run += timedelta(days=1)
        return run

    async def _handle_scheduled_refresh(self, _now: datetime) -> None:
        """Run a scheduled refresh; failures reschedule via the next cycle."""
        await self.async_refresh()
        if not self.last_update_success:
            # _async_update_data did not run to its scheduling line; retry tonight.
            self._schedule_next_refresh()

    @callback
    def async_shutdown_schedule(self) -> None:
        """Cancel the pending scheduled refresh (on unload)."""
        if self._unsub_schedule is not None:
            self._unsub_schedule()
            self._unsub_schedule = None

    # --- Derived views shared by the entities -----------------------------

    def _actionable_infos(
        self, now: datetime
    ) -> Iterator[tuple[date, DayInfo]]:
        """Yield bookable, not-yet-booked, not-dismissed ``(day, info)`` pairs."""
        dismissed = self.dismissed.dates
        return (
            (day, info)
            for day, info in self.data.days.items()
            if info.is_open(now) and not info.booked and day not in dismissed
        )

    def actionable_days(self, now: datetime | None = None) -> list[date]:
        """Bookable, not-yet-booked, not-dismissed days, in date order."""
        now = now or dt_util.now()
        return sorted(day for day, _info in self._actionable_infos(now))

    def next_order_deadline(self, now: datetime | None = None) -> datetime | None:
        """Soonest order deadline among the actionable (unbooked) days."""
        now = now or dt_util.now()
        deadlines = [
            deadline
            for _day, info in self._actionable_infos(now)
            if (deadline := info.order_deadline()) and deadline > now
        ]
        return min(deadlines) if deadlines else None

    def next_booked_day(self, now: datetime | None = None) -> DayInfo | None:
        """The soonest day on or after today with a saved booking."""
        today = (now or dt_util.now()).date()
        booked = sorted(
            (info for d, info in self.data.days.items() if info.booked and d >= today),
            key=lambda info: info.day,
        )
        return booked[0] if booked else None

    def booked_this_week(self, now: datetime | None = None) -> int:
        """Count of booked days in the current ISO week (Mon-Sun)."""
        today = (now or dt_util.now()).date()
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(days=6)
        return sum(
            1 for d, info in self.data.days.items() if info.booked and start <= d <= end
        )
