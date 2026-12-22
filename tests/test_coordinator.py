"""Tests for MbpWroclawCoordinator: polling window, forced refresh, derived values."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mbp_wroclaw.const import (
    CONF_WINDOW_ENABLED,
    CONF_WINDOW_END,
    CONF_WINDOW_START,
)
from custom_components.mbp_wroclaw.coordinator import (
    MbpWroclawCoordinator,
    is_within_window,
)
from custom_components.mbp_wroclaw.exceptions import (
    CannotConnectError,
    InvalidAuthError,
    InvalidResponseError,
)

# Fixed calendar day (December = CET, UTC+1). Times below are Warsaw local time.
TEST_DAY = date(2026, 12, 2)


def _warsaw(hour: int, minute: int = 0) -> datetime:
    """Return the given Warsaw wall-clock time on TEST_DAY as an aware UTC datetime."""
    return datetime(
        TEST_DAY.year,
        TEST_DAY.month,
        TEST_DAY.day,
        hour,
        minute,
        tzinfo=UTC,
    ) - timedelta(hours=1)


async def _build(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    client: MagicMock,
    **options: Any,
) -> MbpWroclawCoordinator:
    """Create a coordinator for `entry` with the given option overrides.

    Sets the HA time zone to Warsaw so `dt_util.now()` matches the window logic.
    """
    await hass.config.async_set_time_zone("Europe/Warsaw")
    entry.add_to_hass(hass)
    if options:
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, **options}
        )
    return MbpWroclawCoordinator(hass, entry, client)


# ----------------------------------------------------------------------
# is_within_window (pure function)
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "start", "end", "expected"),
    [
        # Regular window [07:00, 23:00): start inclusive, end exclusive.
        (time(7, 0), time(7, 0), time(23, 0), True),
        (time(12, 0), time(7, 0), time(23, 0), True),
        (time(22, 59), time(7, 0), time(23, 0), True),
        (time(23, 0), time(7, 0), time(23, 0), False),
        (time(6, 59), time(7, 0), time(23, 0), False),
        (time(3, 0), time(7, 0), time(23, 0), False),
        # Window across midnight: [22:00, 06:00).
        (time(22, 0), time(22, 0), time(6, 0), True),
        (time(23, 30), time(22, 0), time(6, 0), True),
        (time(0, 0), time(22, 0), time(6, 0), True),
        (time(5, 59), time(22, 0), time(6, 0), True),
        (time(6, 0), time(22, 0), time(6, 0), False),
        (time(12, 0), time(22, 0), time(6, 0), False),
        (time(21, 59), time(22, 0), time(6, 0), False),
        # start == end means the whole day.
        (time(0, 0), time(9, 0), time(9, 0), True),
        (time(9, 0), time(9, 0), time(9, 0), True),
        (time(23, 59), time(9, 0), time(9, 0), True),
    ],
)
def test_is_within_window(now: time, start: time, end: time, expected: bool) -> None:
    """Window boundaries, midnight-crossing windows and start == end."""
    assert is_within_window(now, start, end) is expected


# ----------------------------------------------------------------------
# Polling window in _async_update_data
# ----------------------------------------------------------------------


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
async def test_first_refresh_ignores_window(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    loan_factory,
) -> None:
    """Without previous data the window is ignored (first refresh always fetches)."""
    freezer.move_to(_warsaw(3, 0))
    mock_api_client.async_get_loans.return_value = [loan_factory("1")]
    coordinator = await _build(hass, mock_entry, mock_api_client)

    await coordinator.async_refresh()

    mock_api_client.async_get_loans.assert_awaited_once()
    assert coordinator.active_loan_count == 1


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_outside_window_no_api_request(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    loan_factory,
) -> None:
    """Outside the window a scheduled refresh returns cached data without a request."""
    old_loan = loan_factory("1")
    mock_api_client.async_get_loans.return_value = [old_loan]
    freezer.move_to(_warsaw(10, 0))
    coordinator = await _build(hass, mock_entry, mock_api_client)
    await coordinator.async_refresh()
    assert mock_api_client.async_get_loans.await_count == 1

    # Server would now return different data, but it must not be asked.
    mock_api_client.async_get_loans.return_value = [loan_factory("2")]
    freezer.move_to(_warsaw(3, 0))
    await coordinator.async_refresh()

    assert mock_api_client.async_get_loans.await_count == 1
    assert coordinator.data == [old_loan]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_inside_window_requests_api(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    loan_factory,
) -> None:
    """Inside the default window (07:00-23:00) every refresh queries the API."""
    freezer.move_to(_warsaw(10, 0))
    coordinator = await _build(hass, mock_entry, mock_api_client)
    await coordinator.async_refresh()
    await coordinator.async_refresh()

    assert mock_api_client.async_get_loans.await_count == 2


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_window_disabled_always_requests_api(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """With the window switched off, refreshes at night still query the API."""
    freezer.move_to(_warsaw(3, 0))
    coordinator = await _build(
        hass, mock_entry, mock_api_client, **{CONF_WINDOW_ENABLED: False}
    )
    await coordinator.async_refresh()
    await coordinator.async_refresh()

    assert mock_api_client.async_get_loans.await_count == 2


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_forced_refresh_ignores_window(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    loan_factory,
) -> None:
    """async_force_refresh (e.g. after renewal) queries the API even at night."""
    freezer.move_to(_warsaw(10, 0))
    coordinator = await _build(hass, mock_entry, mock_api_client)
    await coordinator.async_refresh()

    freezer.move_to(_warsaw(3, 0))
    fresh = [loan_factory("1"), loan_factory("2")]
    mock_api_client.async_get_loans.return_value = fresh
    await coordinator.async_force_refresh()

    assert mock_api_client.async_get_loans.await_count == 2
    assert coordinator.data == fresh


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_force_flag_is_consumed_after_one_refresh(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """A forced refresh bypasses the window only once; the next night tick is skipped."""
    freezer.move_to(_warsaw(10, 0))
    coordinator = await _build(hass, mock_entry, mock_api_client)
    await coordinator.async_refresh()

    freezer.move_to(_warsaw(3, 0))
    await coordinator.async_force_refresh()
    await coordinator.async_refresh()

    assert mock_api_client.async_get_loans.await_count == 2


@pytest.mark.parametrize(
    ("hour", "minute", "expected_requests"),
    [
        (23, 30, 2),  # inside, late evening
        (0, 0, 2),  # inside, just after midnight
        (5, 59, 2),  # inside, before end
        (6, 0, 1),  # end is exclusive
        (12, 0, 1),  # outside
        (21, 59, 1),  # outside, just before start
        (22, 0, 2),  # start is inclusive
    ],
)
@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_window_across_midnight(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    loan_factory,
    hour: int,
    minute: int,
    expected_requests: int,
) -> None:
    """A window 22:00-06:00 crosses midnight; the boundaries behave as in the pure helper."""
    mock_api_client.async_get_loans.return_value = [loan_factory("1")]
    freezer.move_to(_warsaw(23, 0))
    coordinator = await _build(
        hass,
        mock_entry,
        mock_api_client,
        **{CONF_WINDOW_START: "22:00:00", CONF_WINDOW_END: "06:00:00"},
    )
    await coordinator.async_refresh()  # first refresh, always fetches
    assert mock_api_client.async_get_loans.await_count == 1

    freezer.move_to(_warsaw(hour, minute))
    await coordinator.async_refresh()

    assert mock_api_client.async_get_loans.await_count == expected_requests


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_window_open_triggers_refresh(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """The window-start callback refreshes right away (no need to wait for the tick)."""
    freezer.move_to(_warsaw(3, 0))
    coordinator = await _build(hass, mock_entry, mock_api_client)
    await coordinator.async_refresh()
    assert mock_api_client.async_get_loans.await_count == 1

    freezer.move_to(_warsaw(7, 0))
    await coordinator.async_on_window_start()
    await hass.async_block_till_done()

    assert mock_api_client.async_get_loans.await_count == 2


# ----------------------------------------------------------------------
# Error mapping
# ----------------------------------------------------------------------


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_invalid_auth_maps_to_config_entry_auth_failed(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """InvalidAuthError from the API becomes ConfigEntryAuthFailed (reauth)."""
    freezer.move_to(_warsaw(10, 0))
    mock_api_client.async_get_loans.side_effect = InvalidAuthError("rejected")
    coordinator = await _build(hass, mock_entry, mock_api_client)

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


@pytest.mark.parametrize(
    "error",
    [CannotConnectError("network down"), InvalidResponseError("bad payload")],
)
@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_connection_and_response_errors_map_to_update_failed(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    error: Exception,
) -> None:
    """Network and unexpected-payload errors become UpdateFailed."""
    freezer.move_to(_warsaw(10, 0))
    mock_api_client.async_get_loans.side_effect = error
    coordinator = await _build(hass, mock_entry, mock_api_client)

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_failed_refresh_keeps_last_data_and_marks_unsuccessful(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    loan_factory,
) -> None:
    """After a failed update the previous data stays and last_update_success is False."""
    freezer.move_to(_warsaw(10, 0))
    good = [loan_factory("1")]
    mock_api_client.async_get_loans.return_value = good
    coordinator = await _build(hass, mock_entry, mock_api_client)
    await coordinator.async_refresh()

    mock_api_client.async_get_loans.side_effect = CannotConnectError("timeout")
    await coordinator.async_refresh()

    assert coordinator.last_update_success is False
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.data == good


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_error_logs_do_not_contain_password(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Refresh failures (debug level) must not leak the password."""
    caplog.set_level("DEBUG")
    freezer.move_to(_warsaw(10, 0))
    mock_api_client.async_get_loans.side_effect = InvalidAuthError("rejected")
    coordinator = await _build(hass, mock_entry, mock_api_client)

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert mock_entry.data[CONF_PASSWORD] not in caplog.text


# ----------------------------------------------------------------------
# Derived values
# ----------------------------------------------------------------------


async def _loaded_coordinator(
    hass: HomeAssistant,
    freezer,
    entry: ConfigEntry,
    client: MagicMock,
    make_loans: Callable[[], list],
) -> MbpWroclawCoordinator:
    """Return a coordinator that has already loaded loans at 10:00 Warsaw time.

    Loans are built by `make_loans` only after the clock is frozen, so their
    due dates are relative to TEST_DAY and not to the real current date.
    """
    freezer.move_to(_warsaw(10, 0))
    client.async_get_loans.return_value = make_loans()
    coordinator = await _build(hass, entry, client)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    return coordinator


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_derived_values_mixed_loans(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    loan_factory,
) -> None:
    """Counts and next due date; overdue loans are counted but not used as next due."""
    coordinator = await _loaded_coordinator(
        hass,
        freezer,
        mock_entry,
        mock_api_client,
        lambda: [
            loan_factory("1", due_offset_days=-3),
            loan_factory("2", due_offset_days=5),
            loan_factory("3", due_offset_days=9),
        ],
    )

    assert coordinator.active_loan_count == 3
    assert coordinator.overdue_count == 1
    assert coordinator.has_overdue is True
    assert coordinator.next_due_date == TEST_DAY + timedelta(days=5)
    assert coordinator.days_to_next_due == 5


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_due_today_is_next_due_with_zero_days(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    loan_factory,
) -> None:
    """A loan due today counts as upcoming (0 days), not overdue."""
    coordinator = await _loaded_coordinator(
        hass,
        freezer,
        mock_entry,
        mock_api_client,
        lambda: [
            loan_factory("1", due_offset_days=0),
            loan_factory("2", due_offset_days=4),
        ],
    )

    assert coordinator.has_overdue is False
    assert coordinator.next_due_date == TEST_DAY
    assert coordinator.days_to_next_due == 0


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_only_overdue_loans_have_no_next_due(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    loan_factory,
) -> None:
    """If every loan is overdue there is no next due date."""
    coordinator = await _loaded_coordinator(
        hass,
        freezer,
        mock_entry,
        mock_api_client,
        lambda: [
            loan_factory("1", due_offset_days=-1),
            loan_factory("2", due_offset_days=-7),
        ],
    )

    assert coordinator.active_loan_count == 2
    assert coordinator.overdue_count == 2
    assert coordinator.has_overdue is True
    assert coordinator.next_due_date is None
    assert coordinator.days_to_next_due is None


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.asyncio
async def test_no_loans_derived_values(
    hass: HomeAssistant,
    freezer,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """An empty account yields zero counts and no dates."""
    coordinator = await _loaded_coordinator(
        hass, freezer, mock_entry, mock_api_client, list
    )

    assert coordinator.active_loan_count == 0
    assert coordinator.overdue_count == 0
    assert coordinator.has_overdue is False
    assert coordinator.next_due_date is None
    assert coordinator.days_to_next_due is None
