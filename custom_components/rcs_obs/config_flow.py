"""Config flow for the RCS Online-Bestellsystem integration."""

from collections.abc import Mapping
from typing import Any, override

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_NAME, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    RcsObsAuthError,
    RcsObsClient,
    RcsObsConnectionError,
    RcsObsError,
    discover_config,
)
from .const import (
    CONF_API_URL,
    CONF_BESTELLER_ID,
    CONF_CLIENT,
    CONF_LOGIN,
    CONF_MANDANT_ID,
    CONF_PORTAL_URL,
    DEFAULT_API_URL,
    DEFAULT_CLIENT,
    DOMAIN,
    LOGGER,
)

STEP_PORTAL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PORTAL_URL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.URL, autocomplete="url")
        )
    }
)

STEP_MANUAL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_MANDANT_ID): str,
        vol.Required(CONF_API_URL, default=DEFAULT_API_URL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.URL)
        ),
    }
)

STEP_CREDENTIALS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_LOGIN): TextSelector(
            TextSelectorConfig(autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(
                type=TextSelectorType.PASSWORD, autocomplete="current-password"
            )
        ),
        vol.Optional(CONF_NAME): str,
    }
)


class RcsObsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for RCS-OBS."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise transient flow state."""
        self._tenant: dict[str, Any] = {}

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user pick auto-discovery or manual tenant entry."""
        return self.async_show_menu(step_id="user", menu_options=["portal", "manual"])

    async def async_step_portal(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Discover the tenant + API base from the portal URL (spec §3.4)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            session = async_get_clientsession(self.hass)
            try:
                config = await discover_config(session, user_input[CONF_PORTAL_URL])
            except RcsObsConnectionError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                LOGGER.exception("Unexpected error discovering portal config")
                errors["base"] = "unknown"
            else:
                self._tenant = {
                    CONF_PORTAL_URL: user_input[CONF_PORTAL_URL],
                    CONF_MANDANT_ID: config.mandant_id,
                    CONF_API_URL: config.api_url,
                    CONF_CLIENT: config.client,
                }
                return await self.async_step_credentials()

        return self.async_show_form(
            step_id="portal", data_schema=STEP_PORTAL_SCHEMA, errors=errors
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Fallback: enter the tenant id and API base by hand."""
        if user_input is not None:
            self._tenant = {
                CONF_MANDANT_ID: user_input[CONF_MANDANT_ID],
                CONF_API_URL: user_input[CONF_API_URL],
                CONF_CLIENT: DEFAULT_CLIENT,
            }
            return await self.async_step_credentials()

        return self.async_show_form(step_id="manual", data_schema=STEP_MANUAL_SCHEMA)

    async def async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate the customer login and create the entry (one per child)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            client = RcsObsClient(
                session=async_get_clientsession(self.hass),
                api_url=self._tenant[CONF_API_URL],
                mandant_id=self._tenant[CONF_MANDANT_ID],
                login=user_input[CONF_LOGIN],
                password=user_input[CONF_PASSWORD],
                client=self._tenant.get(CONF_CLIENT, DEFAULT_CLIENT),
            )
            try:
                result = await client.login()
            except RcsObsAuthError:
                errors["base"] = "invalid_auth"
            except RcsObsConnectionError:
                errors["base"] = "cannot_connect"
            except RcsObsError:
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(result.besteller_id)
                self._abort_if_unique_id_configured()
                title = (
                    user_input.get(CONF_NAME)
                    or result.eater_name
                    or user_input[CONF_LOGIN]
                )
                return self.async_create_entry(
                    title=title,
                    data={
                        **self._tenant,
                        CONF_LOGIN: user_input[CONF_LOGIN],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_NAME: title,
                        CONF_BESTELLER_ID: result.besteller_id,
                    },
                )

        return self.async_show_form(
            step_id="credentials", data_schema=STEP_CREDENTIALS_SCHEMA, errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauth after an authentication failure."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Re-enter the password (tenant + login are preserved)."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            client = RcsObsClient(
                session=async_get_clientsession(self.hass),
                api_url=entry.data[CONF_API_URL],
                mandant_id=entry.data[CONF_MANDANT_ID],
                login=entry.data[CONF_LOGIN],
                password=user_input[CONF_PASSWORD],
                client=entry.data.get(CONF_CLIENT, DEFAULT_CLIENT),
            )
            try:
                result = await client.login()
            except RcsObsAuthError:
                errors["base"] = "invalid_auth"
            except RcsObsConnectionError:
                errors["base"] = "cannot_connect"
            except RcsObsError:
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(result.besteller_id)
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(
                            type=TextSelectorType.PASSWORD,
                            autocomplete="current-password",
                        )
                    )
                }
            ),
            description_placeholders={CONF_NAME: entry.title},
            errors=errors,
        )
