"""Shared fixtures for the MBP Wroclaw integration tests.

Existing tests in ``tests/test_api.py`` run without Home Assistant fixtures and
must keep working unchanged. The fixtures below are used by the HA-level tests.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mbp_wroclaw.const import DOMAIN
from custom_components.mbp_wroclaw.models import LoanItem
from custom_components.mbp_wroclaw.parsing import today_warsaw

TEST_USERNAME = "12345678901"
TEST_PASSWORD = "test-password-do-not-log"


@pytest.fixture(autouse=True)
def _restore_event_loop_after_test():
    """Keep a current event loop available for the next test.

    ``unittest.IsolatedAsyncioTestCase`` (used in tests/test_api.py) leaves the
    loop policy with ``set_event_loop(None)``. HA's plugin fixtures call
    ``asyncio.get_event_loop()`` during setup and fail afterwards.
    """
    yield
    try:
        asyncio.get_event_loop_policy().get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def make_loan(
    loan_id: str = "1001",
    *,
    due_offset_days: int = 7,
    renewable: bool = True,
    title: str = "Testowa książka",
) -> LoanItem:
    """Build a LoanItem whose due date is ``due_offset_days`` from today (Warsaw)."""
    today = today_warsaw()
    due = today + timedelta(days=due_offset_days)
    days_remaining = (due - today).days
    return LoanItem(
        loan_id=loan_id,
        title=title,
        author="Autor Testowy",
        volume=None,
        library_name="01 - Testowa",
        library_code="01",
        sub_location=None,
        loan_date=today - timedelta(days=21),
        due_date=due,
        days_remaining=days_remaining,
        is_overdue=days_remaining < 0,
        renewable=renewable,
        max_renew_date=due + timedelta(days=30),
        loan_period="Na 30 dni",
        loan_status="Zwykłe",
        alerts=(),
    )


@pytest.fixture
def loan_factory() -> Callable[..., LoanItem]:
    """Return the ``make_loan`` helper for tests that need custom loans."""
    return make_loan


@pytest.fixture
def mock_entry() -> MockConfigEntry:
    """A config entry for one library card (credentials in data, settings in options)."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="MBP Wrocław ***8901",
        unique_id=TEST_USERNAME,
        data={CONF_USERNAME: TEST_USERNAME, CONF_PASSWORD: TEST_PASSWORD},
        options={},
    )


@pytest.fixture
def mock_api_client():
    """Patch the API client class used by the integration setup.

    The patched instance is an AsyncMock; tests set ``async_get_loans`` /
    ``async_renew_loan`` return values or side effects as needed.
    """
    client = MagicMock()
    client.async_login = AsyncMock(return_value="token")
    client.async_get_loans = AsyncMock(return_value=[])
    client.async_renew_loan = AsyncMock(return_value={})
    with (
        patch("custom_components.mbp_wroclaw.MbpWroclawApiClient", return_value=client),
        patch(
            "custom_components.mbp_wroclaw.config_flow.MbpWroclawApiClient",
            return_value=client,
        ),
    ):
        yield client
