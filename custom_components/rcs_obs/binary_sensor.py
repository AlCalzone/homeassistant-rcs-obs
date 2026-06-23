"""Binary sensor platform for the RCS Online-Bestellsystem integration."""

from collections.abc import Mapping
from typing import Any, override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import RcsObsConfigEntry, RcsObsDataUpdateCoordinator
from .entity import RcsObsEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RcsObsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensor platform."""
    async_add_entities([RcsObsActionableBinarySensor(entry.runtime_data)])


class RcsObsActionableBinarySensor(RcsObsEntity, BinarySensorEntity):
    """On when there is at least one bookable, unbooked, non-dismissed day."""

    _attr_translation_key = "actionable"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: RcsObsDataUpdateCoordinator) -> None:
        """Initialise the binary sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.besteller_id}_actionable"

    @property
    @override
    def is_on(self) -> bool:
        """Whether a booking nudge is warranted."""
        return bool(self.coordinator.actionable_days())

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any]:
        """Expose the actionable dates, their count and the next deadline."""
        days = self.coordinator.actionable_days()
        deadline = self.coordinator.next_order_deadline()
        return {
            "count": len(days),
            "dates": [d.isoformat() for d in days],
            "next_deadline": deadline.isoformat() if deadline else None,
        }
