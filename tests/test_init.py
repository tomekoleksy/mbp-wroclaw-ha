"""Tests for integration setup, unload, retry/reauth and options reload."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mbp_wroclaw import async_setup_entry
from custom_components.mbp_wroclaw.const import (
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_WINDOW_ENABLED,
    CONF_WINDOW_END,
    CONF_WINDOW_START,
    DOMAIN,
)
from custom_components.mbp_wroclaw.exceptions import (
    CannotConnectError,
    InvalidAuthError,
)


# Local, NON-autouse overrides of the HA plugin's autouse fixtures of the same name
# (same approach as tests/test_api.py). Both call asyncio.get_event_loop(), which
# fails after tests/test_api.py (IsolatedAsyncioTestCase) has set the loop to None.
@pytest.fixture
def enable_event_loop_debug() -> None:
    """Shadow HA's autouse loop-debug fixture (see note above)."""


@pytest.fixture
def verify_cleanup() -> None:
    """Shadow HA's autouse cleanup check (see note above)."""


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_setup_and_unload(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """A valid entry loads and unloads cleanly."""
    mock_entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED
    mock_api_client.async_get_loans.assert_awaited()

    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_network_error_during_setup_retries(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """A network failure on first refresh leads to ConfigEntryNotReady (SETUP_RETRY)."""
    mock_api_client.async_get_loans.side_effect = CannotConnectError("network down")
    mock_entry.add_to_hass(hass)

    assert not await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_entry.state is ConfigEntryState.SETUP_RETRY
    mock_api_client.async_get_loans.assert_awaited()


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_invalid_auth_during_setup_starts_reauth(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """Rejected credentials put the entry in SETUP_ERROR and start a reauth flow."""
    mock_api_client.async_get_loans.side_effect = InvalidAuthError("rejected")
    mock_entry.add_to_hass(hass)

    assert not await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    reauth_flows = [
        flow
        for flow in flows
        if flow["context"].get("source") == "reauth"
        and flow["context"].get("entry_id") == mock_entry.entry_id
    ]
    assert len(reauth_flows) == 1


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_options_change_reloads_entry_once(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """Saving options reloads the entry exactly once (no double reload)."""
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    setup_spy = AsyncMock(wraps=async_setup_entry)
    with patch("custom_components.mbp_wroclaw.async_setup_entry", setup_spy):
        result = await hass.config_entries.options.async_init(mock_entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_SCAN_INTERVAL_MINUTES: 120,
                CONF_WINDOW_ENABLED: True,
                CONF_WINDOW_START: "08:00:00",
                CONF_WINDOW_END: "20:00:00",
            },
        )
        await hass.async_block_till_done()

    # One reload = one new setup call (the initial setup happened before the spy).
    assert setup_spy.await_count == 1
    assert mock_entry.state is ConfigEntryState.LOADED
    assert mock_entry.options[CONF_SCAN_INTERVAL_MINUTES] == 120


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_setup_and_reauth_logs_do_not_contain_password(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """At DEBUG level, setup and failure paths must not print the password."""
    caplog.set_level(logging.DEBUG)
    mock_api_client.async_get_loans.side_effect = InvalidAuthError("rejected")
    mock_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_entry.data[CONF_PASSWORD] not in caplog.text
