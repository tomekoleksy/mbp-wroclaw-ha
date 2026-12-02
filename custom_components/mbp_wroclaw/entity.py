"""Base entity for the MBP Wroclaw integration."""

from __future__ import annotations

from homeassistant.const import CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import MbpWroclawConfigEntry, MbpWroclawCoordinator

MANUFACTURER = "Biblioteka MBP Wrocław"
MODEL = "Konto czytelnika"


def masked_card_label(entry: MbpWroclawConfigEntry) -> str:
    """Return a masked card label such as 'Karta ***1234' (never the full number)."""
    card = str(entry.unique_id or entry.data.get(CONF_USERNAME, "")).strip()
    if len(card) >= 4:
        return f"Karta ***{card[-4:]}"
    return "Karta biblioteczna"


class MbpWroclawEntity(CoordinatorEntity[MbpWroclawCoordinator]):
    """Common base: one device per library card, entities read the coordinator."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MbpWroclawCoordinator, key: str) -> None:
        """Set unique id and translation key from `key` (e.g. 'active_loans')."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=masked_card_label(entry),
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Refresh state at local midnight so date-based values do not go stale."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(
                self.hass,
                self._async_midnight,
                hour=0,
                minute=0,
                second=5,
            )
        )

    @callback
    def _async_midnight(self, _now) -> None:
        """Recompute derived values (days to due, 'today' events) after midnight."""
        self.async_write_ha_state()
