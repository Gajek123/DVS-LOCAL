"""Motion events, subscription health and camera availability."""
from homeassistant.components.binary_sensor import BinarySensorEntity, BinarySensorDeviceClass
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .entity import device_info


async def async_setup_entry(hass, entry, async_add_entities):
    entities = [DvsConnection(entry)]
    if entry.runtime_data.motion:
        entities.extend([DvsMotionSensor(entry), DvsMotionConnection(entry)])
    async_add_entities(entities)


class DvsConnection(CoordinatorEntity, BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "connection"

    def __init__(self, entry):
        super().__init__(entry.runtime_data)
        self._attr_unique_id = f"{entry.entry_id}_connection"
        self._attr_device_info = device_info(entry)

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return self.coordinator.last_update_success


class DvsMotionSensor(BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.MOTION
    _attr_translation_key = "motion"

    def __init__(self, entry):
        self.motion = entry.runtime_data.motion
        self._attr_unique_id = f"{entry.entry_id}_motion"
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self):
        self.async_on_remove(self.motion.add_listener(self.async_write_ha_state))

    @property
    def available(self):
        return self.motion.active

    @property
    def is_on(self):
        return self.motion.value

    @property
    def extra_state_attributes(self):
        return {"status": self.motion.status,
                "error_code": self.motion.error_code,
                "phase": self.motion.phase,
                "mode": self.motion.mode,
                "camera_motion": self.motion.state.value,
                "hold_seconds": self.motion.hold,
                "onvif_port": self.motion.port,
                "notifications_received": self.motion.notifications_received,
                "notifications_ignored": self.motion.notifications_ignored,
                "notification_error": self.motion.notification_error,
                "synchronization": self.motion.synchronization,
                "last_event": self.motion.last_event.isoformat() if self.motion.last_event else None}


class DvsMotionConnection(DvsMotionSensor):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "motion_connection"

    def __init__(self, entry):
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_motion_connection"

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return self.motion.active
