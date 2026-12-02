"""Camera-side motion detection on/off."""
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import CameraError
from .entity import device_info


async def async_setup_entry(hass, entry, async_add_entities):
    if "md_enabled" in entry.runtime_data.api.capabilities:
        async_add_entities([DvsMotionDetectionSwitch(entry)])


class DvsMotionDetectionSwitch(CoordinatorEntity, SwitchEntity):
    """Turns detection in the camera itself on or off (region 1, area kept)."""
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "motion_detection"
    _attr_icon = "mdi:motion-sensor"

    def __init__(self, entry):
        super().__init__(entry.runtime_data)
        self._attr_unique_id = f"{entry.entry_id}_motion_detection"
        self._attr_device_info = device_info(entry)

    @property
    def available(self):
        return super().available and self.coordinator.data.md_enabled is not None

    @property
    def is_on(self):
        return self.coordinator.data.md_enabled

    async def _set(self, enabled):
        try:
            state = await self.coordinator.api.set_motion_detection(enabled=enabled)
        except (CameraError, ValueError) as err:
            await self.coordinator.async_request_refresh()
            raise HomeAssistantError(str(err)) from err
        self.coordinator.async_set_updated_data(state)

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)
