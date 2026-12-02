"""Binary sensor platform for the MBP Wroclaw integration."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import MbpWroclawConfigEntry, MbpWroclawCoordinator
from .entity import MbpWroclawEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MbpWroclawConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the binary sensors for one library card."""
    async_add_entities([HasOverdueBinarySensor(entry.runtime_data)])


class HasOverdueBinarySensor(MbpWroclawEntity, BinarySensorEntity):
    """On (problem) when at least one loan is overdue."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: MbpWroclawCoordinator) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, "has_overdue")

    @property
    def is_on(self) -> bool:
        """Return True if any loan is overdue."""
        return self.coordinator.has_overdue
