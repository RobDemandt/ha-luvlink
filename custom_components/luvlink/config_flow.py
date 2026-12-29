"""Config flow for the LuvLink integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import LuvLinkApiClient, LuvLinkAuthError, LuvLinkConnectionError, LuvLinkError
from .const import (
    CONF_ENABLE_WEBSOCKET,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    CONF_USER_ID,
    DEFAULT_ENABLE_WEBSOCKET,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD)
)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): str,
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)

STEP_REAUTH_CONFIRM_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)


class LuvLinkConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for LuvLink."""

    VERSION = 1

    def __init__(self) -> None:
        self._reauth_email: str | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]
            session = async_get_clientsession(self.hass)
            client = LuvLinkApiClient(session)

            try:
                token, user = await client.login(email, password)
            except LuvLinkAuthError:
                errors["base"] = "invalid_auth"
            except LuvLinkConnectionError:
                errors["base"] = "cannot_connect"
            except LuvLinkError:
                _LOGGER.exception("Unexpected LuvLink API error during login")
                errors["base"] = "unknown"
            except Exception:
                _LOGGER.exception("Unexpected error during LuvLink login")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(str(user.id))
                self._abort_if_unique_id_configured()

                return self.async_create_entry(
                    title=user.email or email,
                    data={
                        CONF_EMAIL: user.email or email,
                        CONF_TOKEN: token,
                        CONF_USER_ID: user.id,
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle reauthentication when a stored token is rejected."""
        self._reauth_email = str(entry_data.get(CONF_EMAIL, ""))
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm reauthentication credentials."""
        errors: dict[str, str] = {}
        reauth_entry = self._get_reauth_entry()
        email = self._reauth_email or str(reauth_entry.data.get(CONF_EMAIL, ""))

        if user_input is not None:
            password = user_input[CONF_PASSWORD]
            session = async_get_clientsession(self.hass)
            client = LuvLinkApiClient(session)
            try:
                token, user = await client.login(email, password)
            except LuvLinkAuthError:
                errors["base"] = "invalid_auth"
            except LuvLinkConnectionError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error during LuvLink reauth")
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data_updates={
                        CONF_EMAIL: user.email or email,
                        CONF_TOKEN: token,
                        CONF_USER_ID: user.id,
                    },
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_REAUTH_CONFIRM_DATA_SCHEMA,
            description_placeholders={"email": email},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow handler."""
        return LuvLinkOptionsFlow()


class LuvLinkOptionsFlow(OptionsFlow):
    """Handle LuvLink integration options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage polling interval and real-time WebSocket option."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current_interval = self.config_entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
        )
        current_ws = self.config_entry.options.get(
            CONF_ENABLE_WEBSOCKET, DEFAULT_ENABLE_WEBSOCKET
        )

        schema = vol.Schema(
            {
                vol.Required(CONF_SCAN_INTERVAL, default=current_interval): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
                ),
                vol.Required(CONF_ENABLE_WEBSOCKET, default=current_ws): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
