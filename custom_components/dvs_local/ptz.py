"""Pan/tilt (PTZ) entities; created only for cameras with motors."""
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity
from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.restore_state import RestoreEntity

from .api import CameraError, PTZ_PRESETS
from .entity import device_info

DEFAULT_SPEED = 45
DEFAULT_STEP = 0.5


@dataclass
class PtzSettings:
    """HA-side settings; the camera has no stored PTZ speed of its own."""
    speed: int = DEFAULT_SPEED
    step: float = DEFAULT_STEP
    slot: int = 1


def ptz_enabled(entry):
    mode = entry.options.get("ptz_mode", "auto")
    return mode == "on" or (mode == "auto" and "ptz" in entry.runtime_data.api.capabilities)


def settings(entry):
    coordinator = entry.runtime_data
    if getattr(coordinator, "ptz_settings", None) is None:
        coordinator.ptz_settings = PtzSettings()
    return coordinator.ptz_settings


class PtzEntity:
    _attr_has_entity_name = True

    def _setup(self, entry, key):
        self.entry = entry
        self.api = entry.runtime_data.api
        self.settings = settings(entry)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = device_info(entry)

    async def _call(self, coro):
        try:
            await coro
        except (CameraError, ValueError) as err:
            raise HomeAssistantError(str(err)) from err


BUTTONS = {
    "ptz_up": ("up", "mdi:arrow-up-bold"),
    "ptz_down": ("down", "mdi:arrow-down-bold"),
    "ptz_left": ("left", "mdi:arrow-left-bold"),
    "ptz_right": ("right", "mdi:arrow-right-bold"),
    "ptz_zoom_in": ("zoomin", "mdi:magnify-plus"),
    "ptz_zoom_out": ("zoomout", "mdi:magnify-minus"),
    "ptz_home": ("home", "mdi:home-import-outline"),
    "ptz_stop": ("stop", "mdi:stop"),
    "ptz_patrol_horizontal": ("hscan", "mdi:arrow-left-right"),
    "ptz_patrol_vertical": ("vscan", "mdi:arrow-up-down"),
    "ptz_save_preset": ("save", "mdi:content-save"),
    "ptz_delete_preset": ("delete", "mdi:delete"),
}


class DvsPtzButton(PtzEntity, ButtonEntity):
    def __init__(self, entry, key):
        self._setup(entry, key)
        self.action, self._attr_icon = BUTTONS[key]
        if key in ("ptz_save_preset", "ptz_delete_preset"):
            self._attr_entity_category = EntityCategory.CONFIG

    async def async_press(self):
        s = self.settings
        if self.action in ("save", "delete"):
            await self._call(self.api.preset(self.action, s.slot))
        elif self.action in ("up", "down", "left", "right", "zoomin", "zoomout"):
            await self._call(self.api.ptz_step(self.action, s.speed, s.step))
        else:
            # home/patrols run on the camera until stop or completion.
            await self._call(self.api.ptz(self.action, s.speed))


NUMBERS = {
    # key: (min, max, step, unit, icon, attribute)
    "ptz_speed": (1, 63, 1, None, "mdi:speedometer", "speed"),
    "ptz_step_time": (0.1, 5, 0.1, UnitOfTime.SECONDS, "mdi:timer-outline", "step"),
    "ptz_preset_slot": (1, PTZ_PRESETS, 1, None, "mdi:numeric", "slot"),
}


class DvsPtzNumber(PtzEntity, RestoreNumber):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry, key):
        self._setup(entry, key)
        (self._attr_native_min_value, self._attr_native_max_value, self._attr_native_step,
         self._attr_native_unit_of_measurement, self._attr_icon, self.attr) = NUMBERS[key]
        self._attr_mode = NumberMode.SLIDER if key == "ptz_speed" else NumberMode.BOX

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        value = last.native_value if last else None
        if value is not None and self.native_min_value <= value <= self.native_max_value:
            self._store(value)

    def _store(self, value):
        setattr(self.settings, self.attr, float(value) if self.attr == "step" else int(value))

    @property
    def native_value(self):
        return getattr(self.settings, self.attr)

    async def async_set_native_value(self, value):
        self._store(value)
        self.async_write_ha_state()


class DvsPtzPresetSelect(PtzEntity, SelectEntity, RestoreEntity):
    """Choosing a position moves the camera to that saved preset."""
    _attr_icon = "mdi:crosshairs-gps"

    def __init__(self, entry):
        self._setup(entry, "ptz_preset")
        self._attr_options = [str(n) for n in range(1, PTZ_PRESETS + 1)]
        self._attr_current_option = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state in self._attr_options:
            self._attr_current_option = last.state

    async def async_select_option(self, option):
        await self._call(self.api.preset("goto", int(option)))
        self._attr_current_option = option
        self.async_write_ha_state()
