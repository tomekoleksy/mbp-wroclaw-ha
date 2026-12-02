"""Tests for the MBP Wroclaw binary sensor platform (has_overdue)."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest_asyncio
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mbp_wroclaw.const import DOMAIN
from custom_components.mbp_wroclaw.models import LoanItem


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


def _has_overdue_state(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    entity_id = er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"{entry.entry_id}_has_overdue"
    )
    assert entity_id is not None, "has_overdue not registered"
    state = hass.states.get(entity_id)
    assert state is not None, "has_overdue has no state"
    return state


async def test_no_loans_is_off(hass: HomeAssistant, setup_card) -> None:
    """Without loans there is nothing overdue."""
    entry = await setup_card([])

    assert _has_overdue_state(hass, entry).state == "off"


async def test_upcoming_loans_are_off(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """Loans that are not yet due do not trigger the problem state."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=0),
            loan_factory("1002", due_offset_days=9),
        ]
    )

    assert _has_overdue_state(hass, entry).state == "off"


async def test_overdue_loan_is_on(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """One overdue loan among upcoming ones turns the sensor on."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=-1),
            loan_factory("1002", due_offset_days=9),
        ]
    )

    state = _has_overdue_state(hass, entry)
    assert state.state == "on"
    assert state.attributes["device_class"] == BinarySensorDeviceClass.PROBLEM


async def test_unique_id_translation_key_and_device(
    hass: HomeAssistant, setup_card
) -> None:
    """The binary sensor has a stable unique_id and translation key."""
    entry = await setup_card([])
    entity_id = er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"{entry.entry_id}_has_overdue"
    )
    assert entity_id is not None

    registry_entry = er.async_get(hass).async_get(entity_id)
    assert registry_entry is not None
    assert registry_entry.translation_key == "has_overdue"
    assert registry_entry.unique_id == f"{entry.entry_id}_has_overdue"


async def test_turns_off_when_overdue_loan_is_renewed(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """After the overdue loan gets a new due date and the data is refreshed, it goes off."""
    entry = await setup_card([loan_factory("1001", due_offset_days=-2)])
    assert _has_overdue_state(hass, entry).state == "on"

    mock_api_client.async_get_loans.return_value = [
        loan_factory("1001", due_offset_days=28)
    ]
    await entry.runtime_data.async_force_refresh()
    await hass.async_block_till_done()

    assert _has_overdue_state(hass, entry).state == "off"


async def test_overdue_uses_current_date_not_stale_flag(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """A loan whose due date passed yesterday is overdue even if the snapshot says no."""
    stale = replace(loan_factory("1001", due_offset_days=-1), is_overdue=False)
    entry = await setup_card([stale])

    assert _has_overdue_state(hass, entry).state == "on"
