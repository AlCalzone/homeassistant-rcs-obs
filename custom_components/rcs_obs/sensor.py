"""Sensor platform for the RCS Online-Bestellsystem integration."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .api import format_dish
from .coordinator import RcsObsConfigEntry, RcsObsDataUpdateCoordinator
from .entity import RcsObsEntity

# Coordinator centralises updates; no per-entity parallelism needed.
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class RcsObsSensorEntityDescription(SensorEntityDescription):
    """Describes an RCS-OBS sensor."""

    value_fn: Callable[[RcsObsDataUpdateCoordinator], StateType | date]
    attr_fn: Callable[[RcsObsDataUpdateCoordinator], Mapping[str, Any]] | None = None


def _next_meal_attrs(
    coordinator: RcsObsDataUpdateCoordinator,
) -> Mapping[str, Any]:
    info = coordinator.next_booked_day()
    if info is None:
        return {"dish": None, "amount": None}
    return {
        "dish": format_dish(info.booked_dish, title=True),
        "amount": round(info.booked_amount, 2),
    }


SENSORS: tuple[RcsObsSensorEntityDescription, ...] = (
    RcsObsSensorEntityDescription(
        key="balance",
        translation_key="balance",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
        value_fn=lambda c: round(c.data.balance, 2),
    ),
    RcsObsSensorEntityDescription(
        key="next_booked_meal",
        translation_key="next_booked_meal",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda c: info.day if (info := c.next_booked_day()) else None,
        attr_fn=_next_meal_attrs,
    ),
    RcsObsSensorEntityDescription(
        key="booked_this_week",
        translation_key="booked_this_week",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="meals",
        value_fn=lambda c: c.booked_this_week(),
    ),
    RcsObsSensorEntityDescription(
        key="actionable_days",
        translation_key="actionable_days",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="days",
        value_fn=lambda c: len(c.actionable_days()),
        attr_fn=lambda c: {"dates": [d.isoformat() for d in c.actionable_days()]},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RcsObsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensor platform."""
    coordinator = entry.runtime_data
    async_add_entities(RcsObsSensor(coordinator, desc) for desc in SENSORS)


class RcsObsSensor(RcsObsEntity, SensorEntity):
    """A sensor backed by the coordinator data."""

    entity_description: RcsObsSensorEntityDescription

    def __init__(
        self,
        coordinator: RcsObsDataUpdateCoordinator,
        description: RcsObsSensorEntityDescription,
    ) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.besteller_id}_{description.key}"

    @property
    @override
    def native_value(self) -> StateType | date:
        """Return the sensor value."""
        return self.entity_description.value_fn(self.coordinator)

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return extra attributes, if the description provides them."""
        if self.entity_description.attr_fn is None:
            return None
        return self.entity_description.attr_fn(self.coordinator)
