"""Tests for the MBP Wroclaw services: renew_loan and renew_all."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mbp_wroclaw.const import DOMAIN
from custom_components.mbp_wroclaw.exceptions import (
    CannotConnectError,
    InvalidAuthError,
    InvalidResponseError,
    RenewLoanError,
)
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


def _reauth_flows(hass: HomeAssistant) -> list:
    return [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["handler"] == DOMAIN and flow["context"]["source"] == "reauth"
    ]


async def _renew_loan(
    hass: HomeAssistant, entry: MockConfigEntry, loan_id: str
) -> None:
    await hass.services.async_call(
        DOMAIN,
        "renew_loan",
        {"config_entry": entry.entry_id, "loan_id": loan_id},
        blocking=True,
    )


async def _renew_all(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.services.async_call(
        DOMAIN,
        "renew_all",
        {"config_entry": entry.entry_id},
        blocking=True,
    )


# ---------------------------------------------------------------------------
# renew_loan
# ---------------------------------------------------------------------------


async def test_renew_loan_success_refreshes_coordinator(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """A successful renewal calls the API once and refreshes the loans right away."""
    entry = await setup_card([loan_factory("1001", due_offset_days=2)])
    renewed_due = today_warsaw() + timedelta(days=30)
    calls_before = mock_api_client.async_get_loans.call_count

    async def _renew(loan_id: str) -> dict:
        # The library reports the new due date on the next loan listing.
        mock_api_client.async_get_loans.return_value = [
            loan_factory("1001", due_offset_days=30)
        ]
        return {}

    mock_api_client.async_renew_loan.side_effect = _renew

    await _renew_loan(hass, entry, "1001")

    mock_api_client.async_renew_loan.assert_awaited_once_with("1001")
    assert mock_api_client.async_get_loans.call_count == calls_before + 1
    assert entry.runtime_data.loans[0].due_date == renewed_due


async def test_renew_loan_strips_whitespace_from_loan_id(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """Surrounding whitespace in loan_id is removed before the API call."""
    entry = await setup_card([loan_factory("1001", due_offset_days=2)])

    await _renew_loan(hass, entry, "  1001 ")

    mock_api_client.async_renew_loan.assert_awaited_once_with("1001")


@pytest.mark.parametrize(
    "error", [RenewLoanError, CannotConnectError, InvalidResponseError]
)
async def test_renew_loan_failure_raises_home_assistant_error(
    hass: HomeAssistant,
    setup_card,
    loan_factory,
    mock_api_client: MagicMock,
    error: type[Exception],
) -> None:
    """Renewal failures surface as HomeAssistantError (not a validation error)."""
    entry = await setup_card([loan_factory("1001", due_offset_days=2)])
    calls_before = mock_api_client.async_get_loans.call_count
    mock_api_client.async_renew_loan.side_effect = error("library said no")

    with pytest.raises(HomeAssistantError) as exc_info:
        await _renew_loan(hass, entry, "1001")

    assert type(exc_info.value) is HomeAssistantError
    assert exc_info.value.translation_key == "renew_failed"
    # Nothing changed on the library side, so the loans are not refreshed.
    assert mock_api_client.async_get_loans.call_count == calls_before


async def test_renew_loan_invalid_auth_starts_reauth(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """Rejected credentials during renewal start reauth and raise invalid_auth."""
    entry = await setup_card([loan_factory("1001", due_offset_days=2)])
    mock_api_client.async_renew_loan.side_effect = InvalidAuthError("rejected")

    with pytest.raises(HomeAssistantError) as exc_info:
        await _renew_loan(hass, entry, "1001")

    assert type(exc_info.value) is HomeAssistantError
    assert exc_info.value.translation_key == "invalid_auth"
    assert len(_reauth_flows(hass)) == 1


async def test_renew_loan_blank_loan_id(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """A blank loan_id is rejected with a translatable validation error."""
    entry = await setup_card([loan_factory("1001", due_offset_days=2)])

    with pytest.raises(ServiceValidationError) as exc_info:
        await _renew_loan(hass, entry, "   ")

    assert exc_info.value.translation_key == "invalid_loan_id"
    mock_api_client.async_renew_loan.assert_not_awaited()


async def test_renew_loan_unknown_loan_id(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """A loan id that is not among the card's loans is a validation error."""
    entry = await setup_card([loan_factory("1001", due_offset_days=2)])

    with pytest.raises(ServiceValidationError) as exc_info:
        await _renew_loan(hass, entry, "9999")

    assert exc_info.value.translation_key == "loan_not_found"
    mock_api_client.async_renew_loan.assert_not_awaited()


async def test_renew_loan_not_renewable(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """A loan marked as not renewable is rejected before calling the library."""
    entry = await setup_card([loan_factory("1001", due_offset_days=2, renewable=False)])

    with pytest.raises(ServiceValidationError) as exc_info:
        await _renew_loan(hass, entry, "1001")

    assert exc_info.value.translation_key == "loan_not_renewable"
    mock_api_client.async_renew_loan.assert_not_awaited()


async def test_unknown_config_entry(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """An unknown config entry id is a validation error."""
    await setup_card([loan_factory("1001", due_offset_days=2)])

    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            "renew_loan",
            {"config_entry": "does-not-exist", "loan_id": "1001"},
            blocking=True,
        )

    assert exc_info.value.translation_key == "entry_not_found"
    mock_api_client.async_renew_loan.assert_not_awaited()


async def test_config_entry_not_loaded(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """A card whose entry is not loaded cannot be used for renewals."""
    entry = await setup_card([loan_factory("1001", due_offset_days=2)])
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError) as exc_info:
        await _renew_loan(hass, entry, "1001")

    assert exc_info.value.translation_key == "entry_not_loaded"
    mock_api_client.async_renew_loan.assert_not_awaited()


async def test_missing_required_field_is_rejected(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """Calls without loan_id fail schema validation and never reach the library."""
    entry = await setup_card([loan_factory("1001", due_offset_days=2)])

    with pytest.raises(vol.Invalid) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            "renew_loan",
            {"config_entry": entry.entry_id},
            blocking=True,
        )

    assert "loan_id" in str(exc_info.value)
    mock_api_client.async_renew_loan.assert_not_awaited()


# ---------------------------------------------------------------------------
# renew_all
# ---------------------------------------------------------------------------


async def test_renew_all_renews_only_renewable_loans(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """renew_all skips non-renewable loans and refreshes afterwards."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=2),
            loan_factory("1002", due_offset_days=3, renewable=False),
            loan_factory("1003", due_offset_days=4),
        ]
    )
    calls_before = mock_api_client.async_get_loans.call_count

    await _renew_all(hass, entry)

    assert [c.args for c in mock_api_client.async_renew_loan.await_args_list] == [
        ("1001",),
        ("1003",),
    ]
    assert mock_api_client.async_get_loans.call_count == calls_before + 1


async def test_renew_all_without_renewable_loans(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """With nothing renewable (or no loans at all) renew_all reports a validation error."""
    entry = await setup_card([loan_factory("1001", due_offset_days=2, renewable=False)])

    with pytest.raises(ServiceValidationError) as exc_info:
        await _renew_all(hass, entry)

    assert exc_info.value.translation_key == "no_renewable_loans"
    mock_api_client.async_renew_loan.assert_not_awaited()


async def test_renew_all_partial_failure_continues_and_reports(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """One rejected loan does not stop the others; the failure is reported at the end."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=2),
            loan_factory("1002", due_offset_days=3),
        ]
    )
    calls_before = mock_api_client.async_get_loans.call_count

    async def _renew(loan_id: str) -> dict:
        if loan_id == "1001":
            raise RenewLoanError("rejected by library")
        return {}

    mock_api_client.async_renew_loan.side_effect = _renew

    with pytest.raises(HomeAssistantError) as exc_info:
        await _renew_all(hass, entry)

    assert type(exc_info.value) is HomeAssistantError
    assert exc_info.value.translation_key == "renew_all_failed"
    assert exc_info.value.translation_placeholders == {"failed": "1", "total": "2"}
    assert mock_api_client.async_renew_loan.await_count == 2
    # One loan was renewed, so the loans are refreshed even though the call failed.
    assert mock_api_client.async_get_loans.call_count == calls_before + 1


async def test_renew_all_every_loan_rejected_skips_refresh(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """If nothing was renewed the call fails and no refresh is requested."""
    entry = await setup_card([loan_factory("1001", due_offset_days=2)])
    calls_before = mock_api_client.async_get_loans.call_count
    mock_api_client.async_renew_loan.side_effect = RenewLoanError("rejected")

    with pytest.raises(HomeAssistantError) as exc_info:
        await _renew_all(hass, entry)

    assert exc_info.value.translation_key == "renew_all_failed"
    assert exc_info.value.translation_placeholders == {"failed": "1", "total": "1"}
    assert mock_api_client.async_get_loans.call_count == calls_before


async def test_renew_all_invalid_auth_stops_and_starts_reauth(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """Rejected credentials abort renew_all immediately and start reauth."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=2),
            loan_factory("1002", due_offset_days=3),
        ]
    )
    mock_api_client.async_renew_loan.side_effect = InvalidAuthError("rejected")

    with pytest.raises(HomeAssistantError) as exc_info:
        await _renew_all(hass, entry)

    assert type(exc_info.value) is HomeAssistantError
    assert exc_info.value.translation_key == "invalid_auth"
    mock_api_client.async_renew_loan.assert_awaited_once_with("1001")
    assert len(_reauth_flows(hass)) == 1


async def test_renew_all_invalid_auth_after_success_skips_refresh(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """If auth fails mid-batch after a prior renewal, skip refresh and start reauth."""
    entry = await setup_card(
        [
            loan_factory("1001", due_offset_days=2),
            loan_factory("1002", due_offset_days=3),
        ]
    )
    calls_before = mock_api_client.async_get_loans.call_count

    async def _renew(loan_id: str) -> dict:
        if loan_id == "1002":
            raise InvalidAuthError("rejected")
        return {}

    mock_api_client.async_renew_loan.side_effect = _renew

    with pytest.raises(HomeAssistantError) as exc_info:
        await _renew_all(hass, entry)

    assert type(exc_info.value) is HomeAssistantError
    assert exc_info.value.translation_key == "invalid_auth"
    assert mock_api_client.async_get_loans.call_count == calls_before
    assert len(_reauth_flows(hass)) == 1


async def test_services_registered_once_by_integration_setup(
    hass: HomeAssistant, setup_card
) -> None:
    """Both actions are registered by the integration, not per config entry."""
    await setup_card([])

    assert hass.services.has_service(DOMAIN, "renew_loan")
    assert hass.services.has_service(DOMAIN, "renew_all")
    assert hass.services.has_service(DOMAIN, "get_loans")


# ---------------------------------------------------------------------------
# get_loans
# ---------------------------------------------------------------------------


async def _get_loans(hass: HomeAssistant, entry_id: str) -> dict:
    return await hass.services.async_call(
        DOMAIN,
        "get_loans",
        {"config_entry": entry_id},
        blocking=True,
        return_response=True,
    )


async def test_get_loans_returns_ids_and_renewal_info(
    hass: HomeAssistant, setup_card, loan_factory, mock_api_client: MagicMock
) -> None:
    """get_loans returns every loan with its id and renewal data, by due date."""
    entry = await setup_card(
        [
            loan_factory("1002", due_offset_days=10, renewable=False),
            loan_factory("1001", due_offset_days=2),
        ]
    )
    calls_before = mock_api_client.async_get_loans.call_count
    today = today_warsaw()

    response = await _get_loans(hass, entry.entry_id)

    loans = response["loans"]
    assert [loan["loan_id"] for loan in loans] == ["1001", "1002"]
    first = loans[0]
    assert first["title"] == "Testowa książka"
    assert first["due_date"] == (today + timedelta(days=2)).isoformat()
    assert first["days_remaining"] == 2
    assert first["is_overdue"] is False
    assert first["renewable"] is True
    assert first["max_renew_date"] == (today + timedelta(days=32)).isoformat()
    assert loans[1]["renewable"] is False
    # Served from the coordinator, the library is not contacted.
    assert mock_api_client.async_get_loans.call_count == calls_before


async def test_get_loans_recomputes_overdue_against_today(
    hass: HomeAssistant, setup_card, loan_factory
) -> None:
    """A loan fetched yesterday as due today is reported as overdue today."""
    stale = replace(
        loan_factory("1001", due_offset_days=-1), days_remaining=0, is_overdue=False
    )
    entry = await setup_card([stale])

    response = await _get_loans(hass, entry.entry_id)

    assert response["loans"][0]["days_remaining"] == -1
    assert response["loans"][0]["is_overdue"] is True


async def test_get_loans_empty(hass: HomeAssistant, setup_card) -> None:
    """A card without loans returns an empty list."""
    entry = await setup_card([])

    assert await _get_loans(hass, entry.entry_id) == {"loans": []}


async def test_get_loans_unknown_config_entry(hass: HomeAssistant, setup_card) -> None:
    """An unknown config entry id is a validation error."""
    await setup_card([])

    with pytest.raises(ServiceValidationError) as exc_info:
        await _get_loans(hass, "does-not-exist")

    assert exc_info.value.translation_key == "entry_not_found"
