"""Home Assistant integration for Wroclaw Public Library (MBP Wroclaw)."""

from __future__ import annotations

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import async_track_time_change

from . import services
from .api import MbpWroclawApiClient
from .const import DOMAIN, PLATFORMS
from .coordinator import MbpWroclawConfigEntry, MbpWroclawCoordinator

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the integration-wide services (once, not per config entry)."""
    await services.async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MbpWroclawConfigEntry) -> bool:
    """Set up one library card (config entry)."""
    # Dedicated session per entry: each card gets its own cookie jar (JSESSIONID).
    # Default auto_cleanup=True: HA detaches this session when the entry unloads.
    session = async_create_clientsession(hass)

    client = MbpWroclawApiClient(
        session,
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    coordinator = MbpWroclawCoordinator(hass, entry, client)

    # Raises ConfigEntryNotReady on connection/response errors and
    # ConfigEntryAuthFailed (-> reauth) on rejected credentials.
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    # Options (interval / window) are applied on reload; OptionsFlowWithReload
    # triggers that reload, so no separate update listener is registered here.
    if (window_start := coordinator.window_start) is not None:
        entry.async_on_unload(
            async_track_time_change(
                hass,
                coordinator.async_on_window_start,
                hour=window_start.hour,
                minute=window_start.minute,
                second=0,
            )
        )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MbpWroclawConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
