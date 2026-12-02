"""Config flow and options flow for the MBP Wroclaw integration.

Step/field/error/abort keys used here (must exist in strings.json / translations):
- steps: user, settings, reauth_confirm, init (options flow)
- fields: username, password, scan_interval_minutes, window_enabled,
  window_start, window_end
- errors: cannot_connect, invalid_auth, unknown, interval_too_short, window_invalid
  (all form-level, i.e. errors["base"])
- aborts: already_configured, already_in_progress, reauth_successful

Security: passwords are never logged and never placed in errors or
description_placeholders. The card number is shown only masked (last 4 digits).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import time
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
    TimeSelector,
)

from .api import MbpWroclawApiClient
from .const import (
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_WINDOW_ENABLED,
    CONF_WINDOW_END,
    CONF_WINDOW_START,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_WINDOW_END,
    DEFAULT_WINDOW_START,
    DOMAIN,
    MIN_SCAN_INTERVAL_MINUTES,
)
from .exceptions import CannotConnectError, InvalidAuthError

# Keys of the polling settings (stored in entry.options; entry.data is the fallback).
_SETTING_KEYS = (
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_WINDOW_ENABLED,
    CONF_WINDOW_START,
    CONF_WINDOW_END,
)

_PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(),
        vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR,
    }
)

REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR})


def _coerce_time(value: Any, default: time) -> time:
    """Return `value` as a time; accepts time objects and 'HH:MM[:SS]' strings."""
    if isinstance(value, time):
        return value
    if isinstance(value, str):
        try:
            return time.fromisoformat(value)
        except ValueError:
            return default
    return default


def _settings_schema(defaults: Mapping[str, Any]) -> vol.Schema:
    """Build the polling-settings schema shared by the config and options flows."""
    interval = int(
        defaults.get(CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES)
    )
    window_enabled = bool(defaults.get(CONF_WINDOW_ENABLED, True))
    window_start = _coerce_time(
        defaults.get(CONF_WINDOW_START), DEFAULT_WINDOW_START
    ).isoformat()
    window_end = _coerce_time(
        defaults.get(CONF_WINDOW_END), DEFAULT_WINDOW_END
    ).isoformat()

    return vol.Schema(
        {
            vol.Required(CONF_SCAN_INTERVAL_MINUTES, default=interval): NumberSelector(
                NumberSelectorConfig(
                    # Lower bound enforced in _validate_settings (interval_too_short)
                    # so the user sees our translated error, not a generic schema error.
                    min=1,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                    unit_of_measurement="min",
                )
            ),
            vol.Required(
                CONF_WINDOW_ENABLED, default=window_enabled
            ): BooleanSelector(),
            vol.Required(CONF_WINDOW_START, default=window_start): TimeSelector(),
            vol.Required(CONF_WINDOW_END, default=window_end): TimeSelector(),
        }
    )


def _validate_settings(user_input: Mapping[str, Any]) -> dict[str, str]:
    """Return form-level errors for the polling settings (empty if valid)."""
    if int(user_input[CONF_SCAN_INTERVAL_MINUTES]) < MIN_SCAN_INTERVAL_MINUTES:
        return {"base": "interval_too_short"}
    if user_input[CONF_WINDOW_ENABLED] and _coerce_time(
        user_input[CONF_WINDOW_START], DEFAULT_WINDOW_START
    ) == _coerce_time(user_input[CONF_WINDOW_END], DEFAULT_WINDOW_END):
        return {"base": "window_invalid"}
    return {}


def _settings_to_storage(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Convert form input to options values.

    Times are stored as 'HH:MM:SS' strings: options are persisted as JSON,
    so `time` objects cannot be stored directly.
    """
    return {
        CONF_SCAN_INTERVAL_MINUTES: int(user_input[CONF_SCAN_INTERVAL_MINUTES]),
        CONF_WINDOW_ENABLED: bool(user_input[CONF_WINDOW_ENABLED]),
        CONF_WINDOW_START: _coerce_time(
            user_input[CONF_WINDOW_START], DEFAULT_WINDOW_START
        ).isoformat(),
        CONF_WINDOW_END: _coerce_time(
            user_input[CONF_WINDOW_END], DEFAULT_WINDOW_END
        ).isoformat(),
    }


def _current_settings(entry: ConfigEntry) -> dict[str, Any]:
    """Return current polling settings: options override data."""
    merged = {**entry.data, **entry.options}
    return {key: merged[key] for key in _SETTING_KEYS if key in merged}


def _entry_title(username: str) -> str:
    """Return a masked entry title showing only the last 4 digits of the card."""
    if len(username) >= 8:
        return f"MBP Wrocław ***{username[-4:]}"
    return "MBP Wrocław"


async def _async_check_login(
    hass: HomeAssistant, username: str, password: str
) -> str | None:
    """Try to log in; return None on success or an error key.

    Uses a temporary session (own cookie jar) that is closed afterwards.
    Nothing is logged here, so credentials cannot leak into logs.
    """
    # auto_cleanup=False: detach() is called in finally (HA forbids close() on its sessions).
    session = async_create_clientsession(hass, auto_cleanup=False)
    try:
        await MbpWroclawApiClient(session, username, password).async_login()
    except CannotConnectError:
        return "cannot_connect"
    except InvalidAuthError:
        return "invalid_auth"
    except Exception:  # noqa: BLE001 - spec: any other failure maps to "unknown"
        return "unknown"
    finally:
        session.detach()
    return None


class MbpWroclawConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the setup of one library card (config entry)."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._pending: dict[str, str] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for library card number and password, then verify the login."""
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            password = user_input[CONF_PASSWORD]

            error = await _async_check_login(self.hass, username, password)
            if error is None:
                # unique_id is checked only after a successful login, so the
                # existence of a card cannot be probed without its password.
                await self.async_set_unique_id(username.lower())
                self._abort_if_unique_id_configured()
                self._pending = {CONF_USERNAME: username, CONF_PASSWORD: password}
                return await self.async_step_settings()
            errors["base"] = error

        return self.async_show_form(
            step_id="user", data_schema=USER_SCHEMA, errors=errors
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for polling interval and time window, then create the entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_settings(user_input)
            if not errors:
                return self.async_create_entry(
                    title=_entry_title(self._pending[CONF_USERNAME]),
                    data=dict(self._pending),
                    options=_settings_to_storage(user_input),
                )

        return self.async_show_form(
            step_id="settings",
            data_schema=_settings_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication after the library rejected the credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new password only; the card number stays unchanged."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            password = user_input[CONF_PASSWORD]
            error = await _async_check_login(
                self.hass, entry.data[CONF_USERNAME], password
            )
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: password}
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm", data_schema=REAUTH_SCHEMA, errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> MbpWroclawOptionsFlow:
        """Return the options flow for this integration."""
        return MbpWroclawOptionsFlow()


class MbpWroclawOptionsFlow(OptionsFlowWithReload):
    """Change polling interval and time window of an existing card."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and validate the polling settings."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_settings(user_input)
            if not errors:
                return self.async_create_entry(data=_settings_to_storage(user_input))

        defaults = (
            user_input
            if user_input is not None
            else _current_settings(self.config_entry)
        )
        return self.async_show_form(
            step_id="init",
            data_schema=_settings_schema(defaults),
            errors=errors,
        )
