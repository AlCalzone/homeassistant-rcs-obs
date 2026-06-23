"""Diagnostics support for the RCS Online-Bestellsystem integration."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_NAME, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .const import CONF_BESTELLER_ID, CONF_LOGIN, CONF_MANDANT_ID
from .coordinator import RcsObsConfigEntry

TO_REDACT = {CONF_PASSWORD, CONF_LOGIN, CONF_NAME, CONF_BESTELLER_ID}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: RcsObsConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "entry_data": async_redact_data(dict(entry.data), TO_REDACT),
        "tenant": {CONF_MANDANT_ID: entry.data.get(CONF_MANDANT_ID)},
        "facility": data.facility,
        "group": data.group,
        "balance": data.balance,
        "dismissed_days": [d.isoformat() for d in coordinator.dismissed.dates],
        "days": {
            day.isoformat(): {
                "booked": info.booked,
                "booked_qty": info.booked_qty,
                "booked_amount": round(info.booked_amount, 2),
                "is_holiday": info.is_holiday,
                "is_pause": info.is_pause,
                "menu_count": len(info.menus),
                "order_deadline": (
                    dl.isoformat() if (dl := info.order_deadline()) else None
                ),
            }
            for day, info in sorted(data.days.items())
        },
    }
