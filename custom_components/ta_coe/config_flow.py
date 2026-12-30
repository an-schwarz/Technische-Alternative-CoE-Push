"""Config flow for Technische Alternative CoE integration."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from async_timeout import timeout
from homeassistant import config_entries
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from ta_cmi import ApiError, CoE

from .const import (
    ADDON_DEFAULT_PORT,
    ADDON_HOSTNAME,
    ADDON_PUSH_HOSTNAMES,
    ALLOWED_DOMAINS,
    CONF_CAN_IDS,
    CONF_MIN_UPDATE_INTERVAL,
    CONF_SCAN_INTERVAL,
    DOMAIN,
    MIN_UPDATE_INTERVAL,
    SCAN_INTERVAL,
    _LOGGER,
)


def validate_entity(hass: HomeAssistant, entity_id: str) -> bool:
    """Validate an entity."""
    return entity_id.startswith(ALLOWED_DOMAINS) and hass.states.get(entity_id)


def split_can_ids(raw_ids: str) -> list[int]:
    """Split string to can ids."""
    string_ids = raw_ids.split(",")
    can_ids: list[int] = []

    for id_str in string_ids:
        if not id_str.strip().isdigit():
            raise CANIDError(id_str)

        parsed_id = int(id_str)

        if parsed_id <= 0 or parsed_id > 64:
            raise CANIDError(id_str)

        can_ids.append(parsed_id)

    return can_ids


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Technische Alternative CoE."""

    VERSION: int = 1
    MINOR_VERSION: int = 2

    #For tests
    override_data: dict[str, Any] = {}  # ruff: ignore[mutable-class-default]

    def __init__(self):
        self._config = self.override_data

    async def find_addon(self) -> str | None:
        """Return the url of the CoE to HTTP addon, preferring the push version."""
        for hostname in (*ADDON_PUSH_HOSTNAMES, ADDON_HOSTNAME):
            host = f"http://{hostname}:{ADDON_DEFAULT_PORT}"
            coe: CoE = CoE(host, async_get_clientsession(self.hass))
            try:
                async with timeout(10):
                    await coe.update(1)
            except (TimeoutError, ApiError):
                continue
            else:
                return host

        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial step."""
        errors: dict[str, Any] = {}

        if (
            user_input is None
            and not self._async_current_entries()
            and (addon_host := await self.find_addon())
        ):
            self._config = {CONF_HOST: addon_host}

        if user_input is not None:
            if not user_input[CONF_HOST].startswith("http://"):
                user_input[CONF_HOST] = "http://" + user_input[CONF_HOST]

            try:
                user_input[CONF_CAN_IDS] = split_can_ids(user_input[CONF_CAN_IDS])

                coe: CoE = CoE(
                    user_input[CONF_HOST], async_get_clientsession(self.hass)
                )
                async with timeout(10):
                    await coe.get_server_version()
            except (TimeoutError, ApiError):
                errors["base"] = "cannot_connect"
            except CANIDError:
                errors["base"] = "invalid_can_id"
            except Exception as err:  # ruff: ignore[blind-except]
                _LOGGER.exception("Unexpected exception: %s", err)
                errors["base"] = "unknown"
            else:
                self._config = user_input
                entry_name = user_input[CONF_HOST].replace("http://", "")
                return self.async_create_entry(title=entry_name, data=self._config)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_HOST, default=self._config.get(CONF_HOST, "")
                    ): cv.string,
                    vol.Required(CONF_CAN_IDS): cv.string,
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> OptionsFlowHandler:
        """Get the options flow for this handler."""
        return OptionsFlowHandler(config_entry)


def get_schema(config: dict[str, Any]) -> vol.Schema:
    """Generate the schema."""

    default_interval: timedelta = SCAN_INTERVAL

    if config.get(CONF_SCAN_INTERVAL, None) is not None:
        default_interval = timedelta(minutes=config.get(CONF_SCAN_INTERVAL))

    default_can_ids = ",".join(str(i) for i in config.get(CONF_CAN_IDS, []))

    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=config[CONF_HOST]): cv.string,
            vol.Required(
                CONF_MIN_UPDATE_INTERVAL,
                default=config.get(
                    CONF_MIN_UPDATE_INTERVAL, MIN_UPDATE_INTERVAL.total_seconds()
                ),
            ): vol.All(cv.positive_float, vol.Range(min=1.0, max=60.0)),
            vol.Required(
                CONF_SCAN_INTERVAL, default=default_interval.seconds / 60
            ): vol.All(cv.positive_float, vol.Range(min=0.1, max=60.0)),
            vol.Required(CONF_CAN_IDS, default=default_can_ids): cv.string,
        }
    )


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Handle an option flow for Technische Alternative C.M.I.."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        """Initialize options flow."""
        self.data = dict(config_entry.data)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle options flow."""
        errors: dict[str, Any] = {}

        if user_input is not None and not errors:
            self.data[CONF_SCAN_INTERVAL] = user_input[CONF_SCAN_INTERVAL]
            self.data[CONF_MIN_UPDATE_INTERVAL] = user_input[CONF_MIN_UPDATE_INTERVAL]

            host = user_input[CONF_HOST]
            if not host.startswith("http://"):
                host = "http://" + host

            try:
                if host != self.data[CONF_HOST]:
                    coe = CoE(host, async_get_clientsession(self.hass))
                    async with timeout(10):
                        await coe.get_server_version()
                    self.data[CONF_HOST] = host

                self.data[CONF_CAN_IDS] = split_can_ids(user_input[CONF_CAN_IDS])
            except (TimeoutError, ApiError):
                errors["base"] = "cannot_connect"
            except CANIDError:
                errors["base"] = "invalid_can_id"
            else:
                entry = self.config_entry
                if entry.state is config_entries.ConfigEntryState.SETUP_RETRY:
                    # No update listener is active: apply the new settings and
                    # retry now instead of waiting for the next attempt.
                    self.hass.config_entries.async_update_entry(entry, data=self.data)
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)

                return self.async_create_entry(title="", data=self.data)

        return self.async_show_form(
            step_id="init",
            data_schema=get_schema(self.data),
            errors=errors,
        )


class CANIDError(Exception):
    """Raised when invalid CAN-ID detected."""

    def __init__(self, status: str) -> None:
        """Initialize."""
        super().__init__(status)
        self.status = status
