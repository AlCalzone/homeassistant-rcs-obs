"""Services for the RCS Online-Bestellsystem integration.

``dismiss_day`` / ``restore_day`` toggle a day's local "dismissed" flag so a
bookable-but-unbooked day stops (or resumes) triggering reminders (local HA
state only; nothing is sent back to RCS-OBS). ``get_next_deadline`` returns the
next order deadline for the targeted child(ren).
"""

from datetime import date

import voluptuous as vol

from homeassistant.const import ATTR_DATE, ATTR_ENTITY_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    entity_registry as er,
    service,
)
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import RcsObsConfigEntry, RcsObsDataUpdateCoordinator

SERVICE_DISMISS_DAY = "dismiss_day"
SERVICE_RESTORE_DAY = "restore_day"
SERVICE_NEXT_DEADLINE = "get_next_deadline"

SERVICE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
        vol.Required(ATTR_DATE): cv.date,
    }
)

ENTITY_SCHEMA = vol.Schema({vol.Required(ATTR_ENTITY_ID): cv.entity_ids})


def _coordinators(
    hass: HomeAssistant, entity_ids: list[str]
) -> list[RcsObsDataUpdateCoordinator]:
    """Resolve the unique coordinators behind the targeted entities."""
    registry = er.async_get(hass)
    seen: dict[str, RcsObsDataUpdateCoordinator] = {}
    for entity_id in entity_ids:
        entity = registry.async_get(entity_id)
        if entity is None or entity.platform != DOMAIN or not entity.config_entry_id:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="entity_not_found",
                translation_placeholders={ATTR_ENTITY_ID: entity_id},
            )
        if entity.config_entry_id not in seen:
            entry: RcsObsConfigEntry = service.async_get_config_entry(
                hass, DOMAIN, entity.config_entry_id
            )
            seen[entity.config_entry_id] = entry.runtime_data
    return list(seen.values())


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the dismiss/restore services."""

    async def _async_apply(call: ServiceCall, *, dismiss: bool) -> None:
        day: date = call.data[ATTR_DATE]
        for coordinator in _coordinators(hass, call.data[ATTR_ENTITY_ID]):
            if dismiss:
                await coordinator.dismissed.async_add(day)
            else:
                await coordinator.dismissed.async_remove(day)
            coordinator.async_update_listeners()

    async def async_dismiss_day(call: ServiceCall) -> None:
        await _async_apply(call, dismiss=True)

    async def async_restore_day(call: ServiceCall) -> None:
        await _async_apply(call, dismiss=False)

    async def async_get_next_deadline(call: ServiceCall) -> ServiceResponse:
        """Return the next order deadline for each targeted child."""
        now = dt_util.now()
        children: list[dict] = []
        for coordinator in _coordinators(hass, call.data[ATTR_ENTITY_ID]):
            deadline = coordinator.next_order_deadline(now)
            children.append(
                {
                    "name": coordinator.data.eater_name
                    or coordinator.config_entry.title,
                    "next_deadline": deadline.isoformat() if deadline else None,
                    "in_days": (deadline.date() - now.date()).days
                    if deadline
                    else None,
                    "dates": [d.isoformat() for d in coordinator.actionable_days(now)],
                }
            )
        return {"children": children}

    hass.services.async_register(
        DOMAIN, SERVICE_DISMISS_DAY, async_dismiss_day, SERVICE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_RESTORE_DAY, async_restore_day, SERVICE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_NEXT_DEADLINE,
        async_get_next_deadline,
        ENTITY_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
