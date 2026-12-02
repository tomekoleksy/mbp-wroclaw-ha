"""Config flow and options flow tests for the MBP Wroclaw integration.

Covers the user -> settings steps, login error mapping, duplicate detection,
reauth_confirm and the OptionsFlow. Passwords must never appear in form
errors, description placeholders or logs (plan Krok 10, point 8).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_USER,
    ConfigEntryState,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession as ha_create_clientsession,
)

import custom_components.mbp_wroclaw as integration
from custom_components.mbp_wroclaw import config_flow
from custom_components.mbp_wroclaw.const import DOMAIN
from custom_components.mbp_wroclaw.exceptions import (
    CannotConnectError,
    InvalidAuthError,
)
from tests.conftest import TEST_PASSWORD, TEST_USERNAME

NEW_PASSWORD = "new-password-do-not-log"
WRONG_PASSWORD = "wrong-password-do-not-log"
OTHER_USERNAME = "98765432109"

VALID_SETTINGS: dict[str, Any] = {
    "scan_interval_minutes": 120,
    "window_enabled": True,
    "window_start": "08:00:00",
    "window_end": "22:00:00",
}

EXPECTED_OPTIONS = {
    "scan_interval_minutes": 120,
    "window_enabled": True,
    "window_start": "08:00:00",
    "window_end": "22:00:00",
}


def _assert_no_secret(
    result: Mapping[str, Any],
    caplog: pytest.LogCaptureFixture,
    *secrets: str,
) -> None:
    """Assert that no secret leaks into form errors, placeholders or logs."""
    secrets = secrets or (TEST_PASSWORD,)
    visible = " ".join(
        [
            repr(result.get("errors")),
            repr(result.get("description_placeholders")),
            caplog.text,
        ]
    )
    for secret in secrets:
        assert secret not in visible


async def _start_user(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def _submit_credentials(
    hass,
    flow_id: str,
    username: str = TEST_USERNAME,
    password: str = TEST_PASSWORD,
):
    return await hass.config_entries.flow.async_configure(
        flow_id, {CONF_USERNAME: username, CONF_PASSWORD: password}
    )


async def _reach_settings_step(hass, username: str = TEST_USERNAME):
    init = await _start_user(hass)
    result = await _submit_credentials(hass, init["flow_id"], username=username)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "settings"
    return result


def _login_accepts_only(username: str, password: str):
    """Patch the API client so that only the given username/password pair logs in."""

    def _factory(session, user, pwd):
        client = MagicMock()
        if user == username and pwd == password:
            client.async_login = AsyncMock(return_value="token")
        else:
            client.async_login = AsyncMock(side_effect=InvalidAuthError("rejected"))
        return client

    return patch.object(config_flow, "MbpWroclawApiClient", side_effect=_factory)


@pytest.fixture
def login_session_stub():
    """Replace the aiohttp session of the login helper and of entry setup.

    Keeps tests independent of real aiohttp sessions. The API client itself is
    mocked by ``mock_api_client``, so the behaviour under test does not change.
    """
    session = MagicMock()
    session.close = AsyncMock()
    with (
        patch.object(config_flow, "async_create_clientsession", return_value=session),
        patch.object(integration, "async_create_clientsession", return_value=session),
    ):
        yield session


def _schema_default(schema, key: str):
    """Return the default value of `key` in a voluptuous schema."""
    for marker in schema.schema:
        if marker.schema == key:
            return marker.default()
    raise KeyError(key)


pytestmark = [
    pytest.mark.usefixtures("enable_custom_integrations", "login_session_stub"),
]


# --- user step: success and login errors -------------------------------------


@pytest.mark.asyncio
async def test_full_flow_creates_entry(hass, mock_api_client, caplog):
    """user -> settings -> CREATE_ENTRY with credentials in data and settings in options."""
    caplog.set_level(logging.DEBUG)

    init = await _start_user(hass)
    assert init["type"] == FlowResultType.FORM
    assert init["step_id"] == "user"

    settings = await _submit_credentials(hass, init["flow_id"])
    assert settings["type"] == FlowResultType.FORM
    assert settings["step_id"] == "settings"
    mock_api_client.async_login.assert_awaited_once()
    _assert_no_secret(settings, caplog)

    result = await hass.config_entries.flow.async_configure(
        settings["flow_id"], VALID_SETTINGS
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "MBP Wrocław ***8901"
    assert result["data"] == {
        CONF_USERNAME: TEST_USERNAME,
        CONF_PASSWORD: TEST_PASSWORD,
    }
    assert result["options"] == EXPECTED_OPTIONS
    assert result["result"].unique_id == TEST_USERNAME
    assert TEST_PASSWORD not in caplog.text


@pytest.mark.asyncio
async def test_unique_id_is_lowercase_username(hass, mock_api_client):
    """The unique_id is the card number lowercased."""
    settings = await _reach_settings_step(hass, username="AB12345678")
    result = await hass.config_entries.flow.async_configure(
        settings["flow_id"], VALID_SETTINGS
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "ab12345678"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (CannotConnectError("network down"), "cannot_connect"),
        (InvalidAuthError("rejected"), "invalid_auth"),
        # The message deliberately contains the password: it must not leak.
        (RuntimeError(f"unexpected failure for {TEST_PASSWORD}"), "unknown"),
    ],
)
async def test_login_error_is_shown_on_user_step(
    hass, mock_api_client, caplog, exc, expected
):
    """Login failures map to errors["base"] and the user can retry."""
    caplog.set_level(logging.DEBUG)
    mock_api_client.async_login.side_effect = exc

    init = await _start_user(hass)
    result = await _submit_credentials(hass, init["flow_id"])

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": expected}
    _assert_no_secret(result, caplog)

    mock_api_client.async_login.side_effect = None
    retry = await _submit_credentials(hass, init["flow_id"])
    assert retry["type"] == FlowResultType.FORM
    assert retry["step_id"] == "settings"


@pytest.mark.asyncio
async def test_duplicate_card_aborts(hass, mock_entry, mock_api_client, caplog):
    """A card that is already configured aborts with already_configured."""
    caplog.set_level(logging.DEBUG)
    mock_entry.add_to_hass(hass)

    init = await _start_user(hass)
    result = await _submit_credentials(hass, init["flow_id"])

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    _assert_no_secret(result, caplog)
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


@pytest.mark.asyncio
async def test_second_card_creates_separate_entry(hass, mock_entry, mock_api_client):
    """A different card is stored as a separate config entry."""
    mock_entry.add_to_hass(hass)

    settings = await _reach_settings_step(hass, username=OTHER_USERNAME)
    result = await hass.config_entries.flow.async_configure(
        settings["flow_id"], VALID_SETTINGS
    )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 2
    assert {entry.unique_id for entry in entries} == {TEST_USERNAME, OTHER_USERNAME}


# --- settings step -----------------------------------------------------------


def test_validate_settings_interval_minimum():
    """Helper: intervals below 60 minutes are rejected, 60 is accepted."""
    too_short = {**VALID_SETTINGS, "scan_interval_minutes": 59}
    assert config_flow._validate_settings(too_short) == {"base": "interval_too_short"}
    at_minimum = {**VALID_SETTINGS, "scan_interval_minutes": 60}
    assert config_flow._validate_settings(at_minimum) == {}


@pytest.mark.asyncio
async def test_interval_below_minimum_shows_form_error(hass, mock_api_client):
    """Flow-level expectation: interval 59 re-shows the settings form with an error."""
    settings = await _reach_settings_step(hass)
    result = await hass.config_entries.flow.async_configure(
        settings["flow_id"], {**VALID_SETTINGS, "scan_interval_minutes": 59}
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "settings"
    assert result["errors"] == {"base": "interval_too_short"}


@pytest.mark.asyncio
async def test_interval_at_minimum_is_accepted(hass, mock_api_client):
    """An interval of exactly 60 minutes creates the entry."""
    settings = await _reach_settings_step(hass)
    result = await hass.config_entries.flow.async_configure(
        settings["flow_id"], {**VALID_SETTINGS, "scan_interval_minutes": 60}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["options"]["scan_interval_minutes"] == 60


@pytest.mark.asyncio
async def test_window_enabled_with_equal_start_and_end_is_invalid(
    hass, mock_api_client, caplog
):
    """An enabled window with start == end re-shows the form with window_invalid."""
    caplog.set_level(logging.DEBUG)
    settings = await _reach_settings_step(hass)
    result = await hass.config_entries.flow.async_configure(
        settings["flow_id"],
        {**VALID_SETTINGS, "window_start": "07:00:00", "window_end": "07:00:00"},
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "settings"
    assert result["errors"] == {"base": "window_invalid"}
    _assert_no_secret(result, caplog)

    fixed = await hass.config_entries.flow.async_configure(
        settings["flow_id"], VALID_SETTINGS
    )
    assert fixed["type"] == FlowResultType.CREATE_ENTRY


@pytest.mark.asyncio
async def test_disabled_window_ignores_equal_start_and_end(hass, mock_api_client):
    """With the window switched off, start == end is not an error."""
    settings = await _reach_settings_step(hass)
    result = await hass.config_entries.flow.async_configure(
        settings["flow_id"],
        {
            **VALID_SETTINGS,
            "window_enabled": False,
            "window_start": "07:00:00",
            "window_end": "07:00:00",
        },
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["options"]["window_enabled"] is False


@pytest.mark.asyncio
async def test_login_does_not_close_ha_managed_session(hass, mock_api_client):
    """Flow-level expectation: the login helper must not close the HA session."""
    created = []

    def _factory(hass_, *args, **kwargs):
        session = ha_create_clientsession(hass_, auto_cleanup=False)
        session.close = AsyncMock()  # spy: records whether close() is called
        created.append(session)
        return session

    try:
        with patch.object(
            config_flow, "async_create_clientsession", side_effect=_factory
        ):
            await _reach_settings_step(hass)
        assert len(created) == 1
        assert created[0].close.await_count == 0
    finally:
        for session in created:
            session.detach()


@pytest.mark.asyncio
async def test_entry_unload_does_not_close_ha_session(
    hass, mock_entry, mock_api_client
):
    """Flow-level expectation: unloading an entry must not close the HA session."""
    created = []

    def _factory(hass_, *args, **kwargs):
        session = ha_create_clientsession(hass_, auto_cleanup=False)
        session.close = AsyncMock()  # spy: records whether close() is called
        created.append(session)
        return session

    try:
        mock_entry.add_to_hass(hass)
        with patch.object(
            integration, "async_create_clientsession", side_effect=_factory
        ):
            assert await hass.config_entries.async_setup(mock_entry.entry_id)
            await hass.async_block_till_done()
            assert await hass.config_entries.async_unload(mock_entry.entry_id)
        assert len(created) == 1
        assert created[0].close.await_count == 0
    finally:
        for session in created:
            session.detach()


# --- reauth ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reauth_updates_password(hass, mock_entry, mock_api_client, caplog):
    """Reauth with a valid new password updates the entry and aborts reauth_successful."""
    caplog.set_level(logging.DEBUG)
    mock_entry.add_to_hass(hass)

    with _login_accepts_only(TEST_USERNAME, NEW_PASSWORD):
        init = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_REAUTH, "entry_id": mock_entry.entry_id},
            data=dict(mock_entry.data),
        )
        assert init["type"] == FlowResultType.FORM
        assert init["step_id"] == "reauth_confirm"

        result = await hass.config_entries.flow.async_configure(
            init["flow_id"], {CONF_PASSWORD: NEW_PASSWORD}
        )

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data == {
        CONF_USERNAME: TEST_USERNAME,
        CONF_PASSWORD: NEW_PASSWORD,
    }
    assert TEST_PASSWORD not in caplog.text


@pytest.mark.asyncio
async def test_reauth_with_wrong_password_shows_invalid_auth(
    hass, mock_entry, mock_api_client, caplog
):
    """A rejected password re-shows reauth_confirm with invalid_auth; entry unchanged."""
    caplog.set_level(logging.DEBUG)
    mock_entry.add_to_hass(hass)

    with _login_accepts_only(TEST_USERNAME, NEW_PASSWORD):
        init = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_REAUTH, "entry_id": mock_entry.entry_id},
            data=dict(mock_entry.data),
        )
        result = await hass.config_entries.flow.async_configure(
            init["flow_id"], {CONF_PASSWORD: WRONG_PASSWORD}
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "invalid_auth"}
    _assert_no_secret(result, caplog, TEST_PASSWORD, WRONG_PASSWORD)
    assert mock_entry.data[CONF_PASSWORD] == TEST_PASSWORD


# --- options flow ------------------------------------------------------------


@pytest.mark.asyncio
async def test_options_change_interval_saves_and_reloads(
    hass, mock_entry, mock_api_client, caplog
):
    """Changing the interval stores it in options and schedules exactly one reload."""
    caplog.set_level(logging.DEBUG)
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry, options={"scan_interval_minutes": 180}
    )
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED

    with patch.object(
        hass.config_entries,
        "async_schedule_reload",
        wraps=hass.config_entries.async_schedule_reload,
    ) as reload_mock:
        init = await hass.config_entries.options.async_init(mock_entry.entry_id)
        assert init["type"] == FlowResultType.FORM
        assert init["step_id"] == "init"
        assert _schema_default(init["data_schema"], "scan_interval_minutes") == 180
        _assert_no_secret(init, caplog)

        result = await hass.config_entries.options.async_configure(
            init["flow_id"], {**VALID_SETTINGS, "scan_interval_minutes": 240}
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert mock_entry.options["scan_interval_minutes"] == 240
    assert mock_entry.options["window_start"] == "08:00:00"
    reload_mock.assert_called_once_with(mock_entry.entry_id)
    assert mock_entry.state is ConfigEntryState.LOADED
    assert TEST_PASSWORD not in caplog.text


@pytest.mark.asyncio
async def test_options_invalid_window_is_not_saved(
    hass, mock_entry, mock_api_client, caplog
):
    """An invalid window in the options flow shows an error and changes nothing."""
    caplog.set_level(logging.DEBUG)
    mock_entry.add_to_hass(hass)

    init = await hass.config_entries.options.async_init(mock_entry.entry_id)
    with patch.object(hass.config_entries, "async_schedule_reload") as reload_mock:
        result = await hass.config_entries.options.async_configure(
            init["flow_id"],
            {**VALID_SETTINGS, "window_start": "09:00:00", "window_end": "09:00:00"},
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "init"
    assert result["errors"] == {"base": "window_invalid"}
    _assert_no_secret(result, caplog)
    assert mock_entry.options == {}
    reload_mock.assert_not_called()
