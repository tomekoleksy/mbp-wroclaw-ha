"""DataUpdateCoordinator for the MBP Wroclaw integration."""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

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
from .exceptions import CannotConnectError, InvalidAuthError, InvalidResponseError
from .models import LoanItem
from .parsing import today_warsaw

_LOGGER = logging.getLogger(__name__)

type MbpWroclawConfigEntry = ConfigEntry[MbpWroclawCoordinator]


def _setting(entry: ConfigEntry, key: str, default: Any) -> Any:
    """Read a setting from options, falling back to data, then to the default."""
    if key in entry.options:
        return entry.options[key]
    return entry.data.get(key, default)


def _as_time(value: Any, default: time) -> time:
    """Coerce a stored window boundary (time or 'HH:MM[:SS]' string) to a time."""
    if isinstance(value, time):
        return value
    if isinstance(value, str):
        try:
            return time.fromisoformat(value)
        except ValueError:
            return default
    return default


def is_within_window(now: time, start: time, end: time) -> bool:
    """Return True if `now` lies in [start, end); supports windows across midnight.

    start == end is treated as a full day (window effectively disabled).
    """
    if start == end:
        return True
    if start < end:
        return start <= now < end
    return now >= start or now < end


class MbpWroclawCoordinator(DataUpdateCoordinator[list[LoanItem]]):
    """Polls the library account for loans and exposes derived values."""

    config_entry: MbpWroclawConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MbpWroclawConfigEntry,
        client: MbpWroclawApiClient,
    ) -> None:
        """Initialize the coordinator for a single config entry (library card)."""
        self.client = client
        self._force_refresh = False
        interval = max(
            MIN_SCAN_INTERVAL_MINUTES,
            int(
                _setting(
                    entry,
                    CONF_SCAN_INTERVAL_MINUTES,
                    DEFAULT_SCAN_INTERVAL_MINUTES,
                )
            ),
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(minutes=interval),
        )

    # ------------------------------------------------------------------
    # Window settings
    # ------------------------------------------------------------------

    @property
    def window_enabled(self) -> bool:
        """Return True if the polling window is active."""
        return bool(_setting(self.config_entry, CONF_WINDOW_ENABLED, True))

    @property
    def window_start(self) -> time | None:
        """Return the window start, or None if the window is disabled."""
        if not self.window_enabled:
            return None
        return _as_time(
            _setting(self.config_entry, CONF_WINDOW_START, None),
            DEFAULT_WINDOW_START,
        )

    @property
    def window_end(self) -> time:
        """Return the window end (exclusive)."""
        return _as_time(
            _setting(self.config_entry, CONF_WINDOW_END, None),
            DEFAULT_WINDOW_END,
        )

    async def async_on_window_start(self, _now: datetime | None = None) -> None:
        """Refresh when the polling window opens (scheduled by the setup code)."""
        await self.async_request_refresh()

    async def async_force_refresh(self) -> None:
        """Refresh now, bypassing the polling window (e.g. after a loan renewal)."""
        self._force_refresh = True
        await self.async_refresh()

    # ------------------------------------------------------------------
    # Update logic
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> list[LoanItem]:
        """Fetch loans from the library, respecting the polling window."""
        forced = self._force_refresh
        self._force_refresh = False

        start = self.window_start
        if (
            not forced
            and self.data is not None
            and start is not None
            and not is_within_window(dt_util.now().time(), start, self.window_end)
        ):
            _LOGGER.debug("Outside polling window; skipping loan refresh")
            return self.data

        try:
            return await self.client.async_get_loans()
        except InvalidAuthError as err:
            raise ConfigEntryAuthFailed("Library credentials were rejected") from err
        except (CannotConnectError, InvalidResponseError) as err:
            raise UpdateFailed(
                f"Library request failed ({type(err).__name__})"
            ) from err

    # ------------------------------------------------------------------
    # Derived values (no extra requests)
    # ------------------------------------------------------------------

    @property
    def loans(self) -> list[LoanItem]:
        """Return the loans from the last successful update."""
        return self.data or []

    @property
    def active_loan_count(self) -> int:
        """Return the number of active loans."""
        return len(self.loans)

    @property
    def overdue_count(self) -> int:
        """Return the number of overdue loans (judged against today, not the snapshot flag)."""
        today = today_warsaw()
        return sum(1 for loan in self.loans if loan.is_overdue or loan.due_date < today)

    @property
    def has_overdue(self) -> bool:
        """Return True if at least one loan is overdue."""
        return self.overdue_count > 0

    @property
    def next_due_date(self) -> date | None:
        """Return the earliest due date that is today or later (None if none).

        Overdue loans are ignored on purpose: their due date is already past,
        and `has_overdue`/`overdue_count` cover them.
        """
        today = today_warsaw()
        upcoming = [loan.due_date for loan in self.loans if loan.due_date >= today]
        return min(upcoming) if upcoming else None

    @property
    def days_to_next_due(self) -> int | None:
        """Return days until `next_due_date` (0 = due today), or None."""
        next_due = self.next_due_date
        if next_due is None:
            return None
        return (next_due - today_warsaw()).days
