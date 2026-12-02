"""Sensor platform for the MBP Wroclaw integration."""

from __future__ import annotations

from datetime import date

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import MbpWroclawConfigEntry, MbpWroclawCoordinator
from .entity import MbpWroclawEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MbpWroclawConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the loan sensors for one library card."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            ActiveLoansSensor(coordinator),
            NextDueDateSensor(coordinator),
            DaysToNextDueSensor(coordinator),
            OverdueLoansSensor(coordinator),
        ]
    )


class ActiveLoansSensor(MbpWroclawEntity, SensorEntity):
    """Number of active loans (the list itself lives in the calendar)."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: MbpWroclawCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "active_loans")

    @property
    def native_value(self) -> int:
        """Return the number of active loans."""
        return self.coordinator.active_loan_count


class NextDueDateSensor(MbpWroclawEntity, SensorEntity):
    """Earliest upcoming (not yet overdue) due date."""

    _attr_device_class = SensorDeviceClass.DATE

    def __init__(self, coordinator: MbpWroclawCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "next_due_date")

    @property
    def native_value(self) -> date | None:
        """Return the next due date, or None if there are no upcoming returns."""
        return self.coordinator.next_due_date


class DaysToNextDueSensor(MbpWroclawEntity, SensorEntity):
    """Days until the next due date (0 = due today)."""

    _attr_native_unit_of_measurement = UnitOfTime.DAYS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: MbpWroclawCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "days_to_next_due")

    @property
    def native_value(self) -> int | None:
        """Return the number of days to the next due date."""
        return self.coordinator.days_to_next_due


class OverdueLoansSensor(MbpWroclawEntity, SensorEntity):
    """Number of overdue loans."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: MbpWroclawCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "overdue_loans")

    @property
    def native_value(self) -> int:
        """Return the number of overdue loans."""
        return self.coordinator.overdue_count
