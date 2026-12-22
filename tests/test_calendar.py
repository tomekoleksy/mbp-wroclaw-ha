"""Tests for the MBP Wroclaw calendar: one all-day event per loan, overdue included."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import date, datetime, time, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest_asyncio
from homeassistant.components.calendar import (
    DATA_COMPONENT,
    CalendarEntity,
    CalendarEvent,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mbp_wroclaw.const import DOMAIN, WARSAW_TZ
from custom_components.mbp_wroclaw.models import LoanItem
from custom_components.mbp_wroclaw.parsing import today_warsaw


@pytest_asyncio.fixture
async def setup_card(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> AsyncGenerator[Callable[[list[LoanItem]], Awaitable[MockConfigEntry]]]:
    """Add the card's config entry with the given loans (async_add also sets it up).

    The HA time zone is set to Warsaw so the calendar's "current event" logic
    (computed from Warsaw dates) matches HA's own state calculation.
    """
    session = MagicMock()
    session.close = AsyncMock()

    async def _setup(loans: list[LoanItem]) -> MockConfigEntry:
        await hass.config.async_set_time_zone("Europe/Warsaw")
        mock_api_client.async_get_loans.return_value = loans
        await hass.config_entries.async_add(mock_entry)
        await hass.async_block_till_done()
        assert mock_entry.state is ConfigEntryState.LOADED
        return mock_entry

    with patch(
        "custom_components.mbp_wroclaw.async_create_clientsession",
        return_value=session,
    ):
        yield _setup


def _calendar(
    hass: HomeAssistant, entry: MockConfigEntry
) -> tuple[str, CalendarEntity]:
    entity_id = er.async_get(hass).async_get_entity_id(
        "calendar", DOMAIN, f"{entry.entry_id}_loans"
    )
    assert entity_id is not None, "loans calendar not registered"
    entity = hass.data[DATA_COMPONENT].get_entity(entity_id)
    assert entity is not None
    return entity_id, entity


def _warsaw_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=WARSAW_TZ)


async def _events(
    hass: HomeAssistant, entity: CalendarEntity, start: date, end: date
) -> list[CalendarEvent]:
    """Fetch events for the Warsaw day range [start, end)."""
    return await entity.async_get_events(
        hass, _warsaw_midnight(start), _warsaw_midnight(end)
    )


def _fmt(day: date) -> str:
    return day.strftime("%d.%m.%Y")


async def test_one_all_day_event_per_loan(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """A loan becomes one all-day event: start = due date, end = due date + 1 day."""
    entry = await setup_card([loan_factory("1001", due_offset_days=7)])
    _, calendar = _calendar(hass, entry)
    today = today_warsaw()
    due = today + timedelta(days=7)

    events = await _events(hass, calendar, today, today + timedelta(days=30))

    assert len(events) == 1
    event = events[0]
    assert event.summary == "Zwrot: Testowa książka"
    assert event.start == due
    assert event.end == due + timedelta(days=1)
    assert event.all_day
    assert event.uid == "1001"
    assert "Autor: Autor Testowy" in event.description
    assert "Biblioteka: 01 - Testowa" in event.description
    assert "Prolongata: można prolongować" in event.description
    assert (
        f"Prolongować najpóźniej do: {_fmt(due + timedelta(days=30))}"
        in event.description
    )
    assert "ID wypożyczenia: 1001" in event.description


async def test_each_loan_gets_its_own_event(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """Several loans produce several events, one per loan id."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=2, title="Książka A"),
            loan_factory("1002", due_offset_days=5, title="Książka B"),
            loan_factory("1003", due_offset_days=9, title="Książka C"),
        ]
    )
    _, calendar = _calendar(hass, entry)
    today = today_warsaw()

    events = await _events(hass, calendar, today, today + timedelta(days=30))

    assert sorted(event.uid for event in events) == ["1001", "1002", "1003"]
    assert {event.summary for event in events} == {
        "Zwrot: Książka A",
        "Zwrot: Książka B",
        "Zwrot: Książka C",
    }


async def test_non_renewable_loan_description(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """A loan that cannot be renewed says so in the description."""
    entry = await setup_card([loan_factory("1001", due_offset_days=3, renewable=False)])
    _, calendar = _calendar(hass, entry)
    today = today_warsaw()

    (event,) = await _events(hass, calendar, today, today + timedelta(days=10))

    assert "Prolongata: niedostępna" in event.description
    assert "można prolongować" not in event.description


async def test_overdue_event_runs_until_today(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """An overdue loan starts at its due date and runs until today + 1 day."""
    entry = await setup_card([loan_factory("1001", due_offset_days=-3)])
    _, calendar = _calendar(hass, entry)
    today = today_warsaw()
    due = today - timedelta(days=3)

    events = await _events(
        hass, calendar, today - timedelta(days=5), today + timedelta(days=2)
    )

    assert len(events) == 1
    event = events[0]
    assert event.start == due
    assert event.end == today + timedelta(days=1)
    assert event.summary == "Zwrot: Testowa książka"
    assert event.description.startswith(f"PRZETERMINOWANE (termin zwrotu: {_fmt(due)})")


async def test_due_today_event_is_one_day(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """A loan due today is a single all-day event for today (not overdue)."""
    entry = await setup_card([loan_factory("1001", due_offset_days=0)])
    _, calendar = _calendar(hass, entry)
    today = today_warsaw()

    (event,) = await _events(hass, calendar, today, today + timedelta(days=1))

    assert event.start == today
    assert event.end == today + timedelta(days=1)
    assert "PRZETERMINOWANE" not in event.description


async def test_range_filtering(hass: HomeAssistant, setup_card, loan_factory) -> None:
    """Only events overlapping [start, end) are returned; the end is exclusive."""
    entry = await setup_card([loan_factory("1001", due_offset_days=7)])
    _, calendar = _calendar(hass, entry)
    today = today_warsaw()
    due = today + timedelta(days=7)

    assert await _events(hass, calendar, today, today + timedelta(days=3)) == []
    assert await _events(hass, calendar, today, due) == []  # end is exclusive
    assert (
        await _events(hass, calendar, due + timedelta(days=1), due + timedelta(days=5))
        == []
    )
    assert len(await _events(hass, calendar, due, due + timedelta(days=1))) == 1


async def test_no_loans_no_events(hass: HomeAssistant, setup_card) -> None:
    """Without loans the calendar has no events and no current event."""
    entry = await setup_card([])
    entity_id, calendar = _calendar(hass, entry)
    today = today_warsaw()

    assert await _events(hass, calendar, today, today + timedelta(days=60)) == []
    assert calendar.event is None
    assert hass.states.get(entity_id).state == "off"


async def test_events_come_from_coordinator_without_api_calls(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """Fetching events does not query the library; data comes from the coordinator."""
    entry = await setup_card([loan_factory("1001", due_offset_days=4)])
    _, calendar = _calendar(hass, entry)
    calls_before = mock_api_client.async_get_loans.call_count
    today = today_warsaw()

    await _events(hass, calendar, today, today + timedelta(days=30))
    _ = calendar.event  # the state property must not hit the API either

    assert mock_api_client.async_get_loans.call_count == calls_before


async def test_state_is_on_for_loan_due_today(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """The calendar is 'on' while a loan is due today, with its event as the message."""
    entry = await setup_card([loan_factory("1001", due_offset_days=0, title="Dziś")])
    entity_id, _ = _calendar(hass, entry)

    state = hass.states.get(entity_id)
    assert state.state == "on"
    assert state.attributes["message"] == "Zwrot: Dziś"
    assert state.attributes["all_day"] is True


async def test_overdue_loan_is_the_current_event(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """An overdue loan is 'current' even though an upcoming loan exists."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=5, title="Przyszła"),
            loan_factory("1002", due_offset_days=-3, title="Spóźniona"),
        ]
    )
    entity_id, _ = _calendar(hass, entry)

    state = hass.states.get(entity_id)
    assert state.state == "on"
    assert state.attributes["message"] == "Zwrot: Spóźniona"


async def test_most_overdue_loan_wins(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """Among several overdue loans the one with the earliest due date is current."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=-3, title="Mniej"),
            loan_factory("1002", due_offset_days=-10, title="Najdawniej"),
        ]
    )
    entity_id, calendar = _calendar(hass, entry)

    assert calendar.event.summary == "Zwrot: Najdawniej"
    assert hass.states.get(entity_id).attributes["message"] == "Zwrot: Najdawniej"


async def test_nearest_upcoming_event_when_nothing_is_current(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """With no current loan the calendar shows the nearest upcoming one, state 'off'."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=9, title="Dalej"),
            loan_factory("1002", due_offset_days=4, title="Bliżej"),
        ]
    )
    entity_id, _ = _calendar(hass, entry)
    due = today_warsaw() + timedelta(days=4)

    state = hass.states.get(entity_id)
    assert state.state == "off"
    assert state.attributes["message"] == "Zwrot: Bliżej"
    assert state.attributes["start_time"].startswith(due.isoformat())


async def test_unique_id_and_translation_key(hass: HomeAssistant, setup_card) -> None:
    """The calendar has a stable unique_id and translation key."""
    entry = await setup_card([])
    entity_id, _ = _calendar(hass, entry)

    registry_entry = er.async_get(hass).async_get(entity_id)
    assert registry_entry is not None
    assert registry_entry.unique_id == f"{entry.entry_id}_loans"
    assert registry_entry.translation_key == "loans"
