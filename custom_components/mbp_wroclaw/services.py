"""Service actions for the MBP Wroclaw integration."""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import (
    ATTR_LOAN_ID,
    DOMAIN,
    SERVICE_GET_LOANS,
    SERVICE_RENEW_ALL,
    SERVICE_RENEW_LOAN,
)
from .coordinator import MbpWroclawConfigEntry
from .exceptions import (
    CannotConnectError,
    InvalidAuthError,
    InvalidResponseError,
    RenewLoanError,
)
from .parsing import today_warsaw

_LOGGER = logging.getLogger(__name__)

# Renewal failures that are not auth problems (no details are shown to the user).
RENEW_FAILURES = (RenewLoanError, CannotConnectError, InvalidResponseError)

ATTR_CONFIG_ENTRY = "config_entry"

# Only type checks here; content checks (e.g. empty loan_id) raise
# ServiceValidationError inside the handler so the error is translatable.
RENEW_LOAN_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY): cv.string,
        vol.Required(ATTR_LOAN_ID): cv.string,
    }
)
RENEW_ALL_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY): cv.string,
    }
)
GET_LOANS_SCHEMA = RENEW_ALL_SCHEMA


def _get_loaded_entry(hass: HomeAssistant, entry_id: str) -> MbpWroclawConfigEntry:
    """Return the config entry for `entry_id`, which must be loaded."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_found",
        )
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_loaded",
        )
    return entry


def _invalid_auth_error(
    hass: HomeAssistant, entry: MbpWroclawConfigEntry
) -> HomeAssistantError:
    """Start reauth for the entry and build the error returned to the caller."""
    entry.async_start_reauth(hass)
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="invalid_auth",
    )


async def _async_handle_renew_loan(call: ServiceCall) -> None:
    """Renew one renewable loan of the selected library card."""
    hass = call.hass
    entry = _get_loaded_entry(hass, call.data[ATTR_CONFIG_ENTRY])
    coordinator = entry.runtime_data

    loan_id = call.data[ATTR_LOAN_ID].strip()
    if not loan_id:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="invalid_loan_id",
        )

    loan = next((item for item in coordinator.loans if item.loan_id == loan_id), None)
    if loan is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="loan_not_found",
        )
    if not loan.renewable:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="loan_not_renewable",
        )

    try:
        await coordinator.client.async_renew_loan(loan_id)
    except InvalidAuthError as err:
        raise _invalid_auth_error(hass, entry) from err
    except RENEW_FAILURES as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="renew_failed",
        ) from err

    # Bypass the polling window so the sensors reflect the new due date now.
    await coordinator.async_force_refresh()


async def _async_handle_renew_all(call: ServiceCall) -> None:
    """Renew every renewable loan of the selected library card."""
    hass = call.hass
    entry = _get_loaded_entry(hass, call.data[ATTR_CONFIG_ENTRY])
    coordinator = entry.runtime_data

    targets = [loan.loan_id for loan in coordinator.loans if loan.renewable]
    if not targets:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="no_renewable_loans",
        )

    renewed = 0
    failed = 0
    auth_failed = False
    try:
        for loan_id in targets:
            try:
                await coordinator.client.async_renew_loan(loan_id)
            except RENEW_FAILURES:
                # Keep going: one rejected loan must not block the others.
                failed += 1
            else:
                renewed += 1
    except InvalidAuthError as err:
        auth_failed = True
        raise _invalid_auth_error(hass, entry) from err
    finally:
        if renewed and not auth_failed:
            await coordinator.async_force_refresh()

    _LOGGER.debug("renew_all finished: renewed=%d failed=%d", renewed, failed)
    if failed:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="renew_all_failed",
            translation_placeholders={
                "failed": str(failed),
                "total": str(len(targets)),
            },
        )


async def _async_handle_get_loans(call: ServiceCall) -> ServiceResponse:
    """Return the card's current loans (from the last refresh, no API call)."""
    entry = _get_loaded_entry(call.hass, call.data[ATTR_CONFIG_ENTRY])
    today = today_warsaw()
    loans = []
    for loan in sorted(entry.runtime_data.loans, key=lambda item: item.due_date):
        data = loan.to_dict()
        # The stored values were computed at fetch time; judge them against today.
        data["days_remaining"] = (loan.due_date - today).days
        data["is_overdue"] = loan.is_overdue or loan.due_date < today
        loans.append(data)
    return {"loans": loans}


async def async_setup_services(hass: HomeAssistant) -> None:
    """Register integration services (once, from async_setup)."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_RENEW_LOAN,
        _async_handle_renew_loan,
        schema=RENEW_LOAN_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RENEW_ALL,
        _async_handle_renew_all,
        schema=RENEW_ALL_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_LOANS,
        _async_handle_get_loans,
        schema=GET_LOANS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
