"""Detected illumination controls."""
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import CameraError
from .entity import device_info


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(DvsNumber(entry, kind) for kind in ("lamp_timeout", "ir_threshold")
                       if kind in entry.runtime_data.api.capabilities)


class DvsNumber(CoordinatorEntity, NumberEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_step = 1

    def __init__(self, entry, kind):
        super().__init__(entry.runtime_data)
        self.kind = kind
        self._attr_unique_id = f"{entry.entry_id}_{kind}"
        self._attr_translation_key = kind
        self._attr_device_info = device_info(entry)
        self._attr_native_min_value = 5 if kind == "lamp_timeout" else 1
        self._attr_native_max_value = 300 if kind == "lamp_timeout" else 1024
        self._attr_native_unit_of_measurement = UnitOfTime.SECONDS if kind == "lamp_timeout" else None
        self._attr_icon = "mdi:timer-outline" if kind == "lamp_timeout" else "mdi:theme-light-dark"

    @property
    def available(self):
        return super().available and getattr(self.coordinator.data, self.kind) is not None

    @property
    def native_value(self):
        return getattr(self.coordinator.data, self.kind)

    async def async_set_native_value(self, value):
        try:
            state = await self.coordinator.api.set_number(self.kind, value)
        except (CameraError, ValueError) as err:
            await self.coordinator.async_request_refresh()
            raise HomeAssistantError(str(err)) from err
        self.coordinator.async_set_updated_data(state)
