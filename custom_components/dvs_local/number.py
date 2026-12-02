"""Detected illumination controls."""
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import CameraError
from .entity import device_info
from .ptz import NUMBERS, DvsPtzNumber, ptz_enabled


async def async_setup_entry(hass, entry, async_add_entities):
    entities = [DvsNumber(entry, kind) for kind in ("lamp_timeout", "ir_threshold", "md_sensitivity")
                if kind in entry.runtime_data.api.capabilities]
    if ptz_enabled(entry):
        entities.extend(DvsPtzNumber(entry, key) for key in NUMBERS)
    async_add_entities(entities)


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
        self._attr_native_min_value, self._attr_native_max_value, icon = {
            "lamp_timeout": (5, 300, "mdi:timer-outline"),
            "ir_threshold": (1, 1024, "mdi:theme-light-dark"),
            "md_sensitivity": (1, 100, "mdi:motion-sensor"),
        }[kind]
        self._attr_icon = icon
        self._attr_native_unit_of_measurement = UnitOfTime.SECONDS if kind == "lamp_timeout" else None
        if kind == "md_sensitivity":
            self._attr_mode = NumberMode.SLIDER

    @property
    def available(self):
        return super().available and getattr(self.coordinator.data, self.kind) is not None

    @property
    def native_value(self):
        return getattr(self.coordinator.data, self.kind)

    async def async_set_native_value(self, value):
        try:
            if self.kind == "md_sensitivity":
                state = await self.coordinator.api.set_motion_detection(sensitivity=int(value))
            else:
                state = await self.coordinator.api.set_number(self.kind, value)
        except (CameraError, ValueError) as err:
            await self.coordinator.async_request_refresh()
            raise HomeAssistantError(str(err)) from err
        self.coordinator.async_set_updated_data(state)
