"""Read-only diagnostics detected on each camera."""
from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .entity import device_info


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(DvsSensor(entry, kind) for kind in ("model", "firmware", "hardware", "sd_status")
                       if kind in entry.runtime_data.api.capabilities)


class DvsSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry, kind):
        super().__init__(entry.runtime_data)
        self.kind = kind
        self._attr_unique_id = f"{entry.entry_id}_{kind}"
        self._attr_translation_key = kind
        self._attr_device_info = device_info(entry)

    @property
    def available(self):
        return super().available and getattr(self.coordinator.data, self.kind) is not None

    @property
    def native_value(self):
        return getattr(self.coordinator.data, self.kind)
