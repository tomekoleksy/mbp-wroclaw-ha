"""Tests for the MBP Wroclaw sensor platform (loan counters and next due date)."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest_asyncio
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mbp_wroclaw.const import DOMAIN
from custom_components.mbp_wroclaw.models import LoanItem
from custom_components.mbp_wroclaw.parsing import today_warsaw

SENSOR_KEYS = ("active_loans", "next_due_date", "days_to_next_due", "overdue_loans")
# Card number from conftest.TEST_USERNAME; the device name must show only the tail.
FULL_CARD_NUMBER = "12345678901"


@pytest_asyncio.fixture
async def setup_card(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> AsyncGenerator[Callable[[list[LoanItem]], Awaitable[MockConfigEntry]]]:
    """Add the card's config entry with the given loans (async_add also sets it up).

    The API client is already mocked by ``mock_api_client``; the HA-managed HTTP
    session is replaced too, because the harness rejects closing it at teardown.
    """
    session = MagicMock()
    session.close = AsyncMock()

    async def _setup(loans: list[LoanItem]) -> MockConfigEntry:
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


def _sensor_state(hass: HomeAssistant, entry: MockConfigEntry, key: str) -> Any:
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{key}"
    )
    assert entity_id is not None, f"sensor {key} not registered"
    state = hass.states.get(entity_id)
    assert state is not None, f"sensor {key} has no state"
    return state


async def test_no_loans(hass: HomeAssistant, setup_card) -> None:
    """Without loans: count 0, no date and no days value (unknown)."""
    entry = await setup_card([])

    assert _sensor_state(hass, entry, "active_loans").state == "0"
    assert _sensor_state(hass, entry, "next_due_date").state == "unknown"
    assert _sensor_state(hass, entry, "days_to_next_due").state == "unknown"
    assert _sensor_state(hass, entry, "overdue_loans").state == "0"


async def test_single_loan(hass: HomeAssistant, setup_card, loan_factory) -> None:
    """One loan due in 7 days is reflected in every sensor."""
    entry = await setup_card([loan_factory("1001", due_offset_days=7)])
    due = today_warsaw() + timedelta(days=7)

    assert _sensor_state(hass, entry, "active_loans").state == "1"
    assert _sensor_state(hass, entry, "next_due_date").state == due.isoformat()
    assert _sensor_state(hass, entry, "days_to_next_due").state == "7"
    assert _sensor_state(hass, entry, "overdue_loans").state == "0"


async def test_multiple_loans_next_due_is_earliest(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """With several loans the next due date is the earliest upcoming one."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=20),
            loan_factory("1002", due_offset_days=3),
            loan_factory("1003", due_offset_days=10),
        ]
    )
    due = today_warsaw() + timedelta(days=3)

    assert _sensor_state(hass, entry, "active_loans").state == "3"
    assert _sensor_state(hass, entry, "next_due_date").state == due.isoformat()
    assert _sensor_state(hass, entry, "days_to_next_due").state == "3"
    assert _sensor_state(hass, entry, "overdue_loans").state == "0"


async def test_loan_due_today(hass: HomeAssistant, setup_card, loan_factory) -> None:
    """A loan due today is upcoming with 0 days left."""
    entry = await setup_card([loan_factory("1001", due_offset_days=0)])

    assert _sensor_state(hass, entry, "next_due_date").state == (
        today_warsaw().isoformat()
    )
    assert _sensor_state(hass, entry, "days_to_next_due").state == "0"
    assert _sensor_state(hass, entry, "overdue_loans").state == "0"


async def test_overdue_loan_counted_and_ignored_for_next_due(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """Overdue loans count as overdue; the next due date skips them."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=-3),
            loan_factory("1002", due_offset_days=5),
        ]
    )
    due = today_warsaw() + timedelta(days=5)

    assert _sensor_state(hass, entry, "active_loans").state == "2"
    assert _sensor_state(hass, entry, "overdue_loans").state == "1"
    assert _sensor_state(hass, entry, "next_due_date").state == due.isoformat()
    assert _sensor_state(hass, entry, "days_to_next_due").state == "5"


async def test_only_overdue_loans(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """When every loan is overdue there is no upcoming due date."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=-2),
            loan_factory("1002", due_offset_days=-10),
        ]
    )

    assert _sensor_state(hass, entry, "active_loans").state == "2"
    assert _sensor_state(hass, entry, "overdue_loans").state == "2"
    assert _sensor_state(hass, entry, "next_due_date").state == "unknown"
    assert _sensor_state(hass, entry, "days_to_next_due").state == "unknown"


async def test_device_class_and_unit(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """next_due_date is a DATE sensor; days_to_next_due is measured in days."""
    entry = await setup_card([loan_factory("1001", due_offset_days=7)])

    next_due = _sensor_state(hass, entry, "next_due_date")
    assert next_due.attributes["device_class"] == SensorDeviceClass.DATE

    days = _sensor_state(hass, entry, "days_to_next_due")
    assert days.attributes["unit_of_measurement"] == UnitOfTime.DAYS


async def test_active_loans_has_no_list_attribute(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """The loan list lives only in the calendar; no sensor carries a list attribute."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=7),
            loan_factory("1002", due_offset_days=-1),
        ]
    )

    for key in SENSOR_KEYS:
        attributes = _sensor_state(hass, entry, key).attributes
        assert "loans" not in attributes
        assert not any(isinstance(value, list) for value in attributes.values()), key


async def test_unique_ids_translation_keys_and_device(
    hass: HomeAssistant, setup_card
) -> None:
    """Each sensor has a stable unique_id, a translation key and a masked device name."""
    entry = await setup_card([])
    registry = er.async_get(hass)

    for key in SENSOR_KEYS:
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_{key}"
        )
        assert entity_id is not None, key
        registry_entry = registry.async_get(entity_id)
        assert registry_entry is not None
        assert registry_entry.translation_key == key

        assert registry_entry.device_id is not None
        device = dr.async_get(hass).async_get(registry_entry.device_id)
        assert device is not None
        assert device.name == "Karta ***8901"
        assert FULL_CARD_NUMBER not in (device.name or "")


async def test_state_follows_coordinator_refresh(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """After the library reports a new loan list the sensors show the new values."""
    entry = await setup_card([loan_factory("1001", due_offset_days=7)])
    assert _sensor_state(hass, entry, "active_loans").state == "1"

    mock_api_client.async_get_loans.return_value = [
        loan_factory("1001", due_offset_days=7),
        loan_factory("1002", due_offset_days=-1),
    ]
    await entry.runtime_data.async_force_refresh()
    await hass.async_block_till_done()

    assert _sensor_state(hass, entry, "active_loans").state == "2"
    assert _sensor_state(hass, entry, "overdue_loans").state == "1"


async def test_overdue_uses_current_date_not_stale_flag(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """A loan whose due date passed yesterday is overdue even if the snapshot says no."""
    stale = replace(loan_factory("1001", due_offset_days=-1), is_overdue=False)
    entry = await setup_card([stale])

    assert _sensor_state(hass, entry, "overdue_loans").state == "1"
