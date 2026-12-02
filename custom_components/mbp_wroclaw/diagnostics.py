"""Diagnostics support for the MBP Wroclaw integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .coordinator import MbpWroclawConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MbpWroclawConfigEntry
) -> dict[str, Any]:
    """Return redacted config entry data and a summary of the coordinator state."""
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(
            {"data": dict(entry.data), "options": dict(entry.options)},
            {CONF_PASSWORD, CONF_USERNAME},
        ),
        "summary": {
            "last_update_success": coordinator.last_update_success,
            "update_interval_minutes": (
                int(coordinator.update_interval.total_seconds() // 60)
                if coordinator.update_interval
                else None
            ),
            "window_enabled": coordinator.window_enabled,
            "window_start": (
                coordinator.window_start.isoformat()
                if coordinator.window_start
                else None
            ),
            "window_end": coordinator.window_end.isoformat(),
            "active_loan_count": coordinator.active_loan_count,
            "overdue_count": coordinator.overdue_count,
            "next_due_date": (
                coordinator.next_due_date.isoformat()
                if coordinator.next_due_date
                else None
            ),
            "days_to_next_due": coordinator.days_to_next_due,
            "loans": [
                {
                    "loan_id": loan.loan_id,
                    "due_date": loan.due_date.isoformat(),
                    "is_overdue": loan.is_overdue,
                    "renewable": loan.renewable,
                }
                for loan in coordinator.loans
            ],
        },
    }
