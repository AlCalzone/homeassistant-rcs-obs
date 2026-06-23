"""Base entity for the RCS Online-Bestellsystem integration."""

from yarl import URL

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_MANDANT_ID, CONF_PORTAL_URL, DOMAIN
from .coordinator import RcsObsDataUpdateCoordinator


def _readable_host(raw: str | None) -> str | None:
    """Return the Unicode (umlaut) host, decoding IDNA/punycode (``xn--…``)."""
    if not raw:
        return None
    try:
        return URL(f"https://{raw}").host or raw
    except ValueError, UnicodeError:
        return raw


class RcsObsEntity(CoordinatorEntity[RcsObsDataUpdateCoordinator]):
    """Base entity tying every entity to the child's device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: RcsObsDataUpdateCoordinator) -> None:
        """Initialise the entity and its device info."""
        super().__init__(coordinator)
        data = coordinator.data
        entry_data = coordinator.config_entry.data

        # The "manufacturer" the user recognises is their caterer / portal, not
        # the RCS software vendor. Prefer the portal host the user entered, then
        # the login domain; decode punycode so it reads as the umlaut host.
        portal_url = entry_data.get(CONF_PORTAL_URL)
        host = _readable_host(
            (URL(portal_url).host if portal_url else None) or data.domain
        )
        manufacturer = host or entry_data[CONF_MANDANT_ID]

        model = (
            " – ".join(p for p in (data.facility, data.group) if p)
            or "Online-Bestellsystem"
        )
        configuration_url = portal_url or (f"https://{host}" if host else None)

        self.device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, coordinator.besteller_id)},
            name=data.eater_name or coordinator.config_entry.title,
            manufacturer=manufacturer,
            model=model,
            configuration_url=configuration_url,
        )
