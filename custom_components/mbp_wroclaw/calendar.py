"""Calendar platform for the MBP Wroclaw integration.

One all-day event per active loan (return date). Overdue loans are stretched
up to today so they stay visible and count as "current".
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import cast

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import WARSAW_TZ
from .coordinator import MbpWroclawConfigEntry, MbpWroclawCoordinator
from .entity import MbpWroclawEntity
from .models import LoanItem
from .parsing import today_warsaw


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MbpWroclawConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the loans calendar for one library card."""
    async_add_entities([MbpWroclawCalendar(entry.runtime_data)])


def _fmt(day: date) -> str:
    """Format a date the way Polish users write it: DD.MM.YYYY."""
    return day.strftime("%d.%m.%Y")


def _loan_event(loan: LoanItem, today: date) -> CalendarEvent:
    """Build the all-day return event for a single loan."""
    past_due = loan.is_overdue or loan.due_date < today
    # Overdue loans run until today so they stay visible as "current".
    last_day = max(today, loan.due_date) if past_due else loan.due_date
    lines: list[str] = []
    if past_due:
        lines.append(f"PRZETERMINOWANE (termin zwrotu: {_fmt(loan.due_date)})")
    if loan.author:
        lines.append(f"Autor: {loan.author}")
    lines.append(f"Biblioteka: {loan.library_name}")
    lines.append(
        "Prolongata: można prolongować" if loan.renewable else "Prolongata: niedostępna"
    )
    if loan.max_renew_date:
        lines.append(f"Prolongować najpóźniej do: {_fmt(loan.max_renew_date)}")
    # calendar.get_events does not return the uid, so expose the id here too.
    lines.append(f"ID wypożyczenia: {loan.loan_id}")
    return CalendarEvent(
        uid=loan.loan_id,
        summary=f"Zwrot: {loan.title}",
        start=loan.due_date,
        end=last_day + timedelta(days=1),
        description="\n".join(lines),
    )


def _start(event: CalendarEvent) -> date:
    """Return the start day of an all-day event."""
    return cast(date, event.start)


def _end(event: CalendarEvent) -> date:
    """Return the exclusive end day of an all-day event."""
    return cast(date, event.end)


def _overlaps(event: CalendarEvent, range_start: date, range_end: date) -> bool:
    """Return True if an all-day event intersects [range_start, range_end)."""
    return _start(event) < range_end and _end(event) > range_start


class MbpWroclawCalendar(MbpWroclawEntity, CalendarEntity):
    """Calendar of loan return dates, fed from coordinator data (no API calls)."""

    def __init__(self, coordinator: MbpWroclawCoordinator) -> None:
        """Initialize the calendar."""
        super().__init__(coordinator, "loans")

    def _events(self) -> list[CalendarEvent]:
        """Return one event per loan from the coordinator's current data."""
        today = today_warsaw()
        return [_loan_event(loan, today) for loan in self.coordinator.loans]

    @property
    def event(self) -> CalendarEvent | None:
        """Return the current event, or else the nearest upcoming one.

        Current = due today or overdue (covers today). If there is none, the
        earliest event starting after today. Among several current events,
        the earliest start (most overdue) wins.
        """
        today = today_warsaw()
        events = self._events()
        current = [e for e in events if _start(e) <= today < _end(e)]
        if current:
            return min(current, key=_start)
        upcoming = [e for e in events if _start(e) > today]
        return min(upcoming, key=_start) if upcoming else None

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Return events intersecting [start_date, end_date) (Warsaw calendar days)."""
        range_start = start_date.astimezone(WARSAW_TZ).date()
        range_end = end_date.astimezone(WARSAW_TZ).date()
        return [e for e in self._events() if _overlaps(e, range_start, range_end)]
