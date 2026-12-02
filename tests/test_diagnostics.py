"""Tests for the MBP Wroclaw diagnostics support."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from unittest.mock import AsyncMock, MagicMock, patch

import pytest_asyncio
from homeassistant.components.diagnostics import REDACTED
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mbp_wroclaw.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.mbp_wroclaw.models import LoanItem
from tests.conftest import TEST_PASSWORD, TEST_USERNAME


@pytest_asyncio.fixture
async def setup_card(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> AsyncGenerator[Callable[[list[LoanItem]], Awaitable[MockConfigEntry]]]:
    """Add the card's config entry with the given loans."""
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


async def test_diagnostics_redacts_credentials_and_summarizes_loans(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """Diagnostics must redact username/password and expose loan summary data."""
    loans = [
        loan_factory("1001", due_offset_days=5, renewable=True),
        loan_factory("1002", due_offset_days=-2, renewable=False),
    ]
    entry = await setup_card(loans)

    result = await async_get_config_entry_diagnostics(hass, entry)
    serialized = json.dumps(result)

    assert TEST_USERNAME not in serialized
    assert TEST_PASSWORD not in serialized
    assert result["entry"]["data"][CONF_USERNAME] == REDACTED
    assert result["entry"]["data"][CONF_PASSWORD] == REDACTED

    summary = result["summary"]
    assert summary["last_update_success"] is True
    assert summary["active_loan_count"] == 2
    assert summary["overdue_count"] == 1
    assert summary["days_to_next_due"] == 5
    assert summary["loans"] == [
        {
            "loan_id": "1001",
            "due_date": loans[0].due_date.isoformat(),
            "is_overdue": False,
            "renewable": True,
        },
        {
            "loan_id": "1002",
            "due_date": loans[1].due_date.isoformat(),
            "is_overdue": True,
            "renewable": False,
        },
    ]
