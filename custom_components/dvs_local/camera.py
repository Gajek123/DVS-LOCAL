"""Native camera entity with JPEG stills and optional RTSP live stream."""
from homeassistant.components.camera import Camera, CameraEntityFeature

from .api import CameraError
from .entity import device_info


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([DvsCamera(entry)])


class DvsCamera(Camera):
    _attr_has_entity_name = True
    _attr_translation_key = 'camera'
    _attr_should_poll = False

    def __init__(self, entry):
        super().__init__()
        self.coordinator = entry.runtime_data
        self.media = self.coordinator.media
        self.profile = entry.options.get('stream_profile', 'sub')
        self._attr_unique_id = f'{entry.entry_id}_camera'
        self._attr_device_info = device_info(entry)
        self._attr_supported_features = CameraEntityFeature.STREAM if self.media.stream_url(self.profile) else CameraEntityFeature(0)
        self._attr_use_stream_for_stills = False

    @property
    def available(self):
        return self.coordinator.last_update_success

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_listener(self.async_write_ha_state))

    async def async_camera_image(self, width=None, height=None):
        try:
            return await self.media.snapshot()
        except CameraError:
            return None

    async def stream_source(self):
        return self.media.stream_url(self.profile)
