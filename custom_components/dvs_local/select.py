"""Native Home Assistant select entities."""
from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import DvsConfigEntry
from homeassistant.const import EntityCategory

from .api import CameraError, DETECTION_TYPES
from .const import DOMAIN, INFRARED_MODES, LAMP_MODES
from .coordinator import DvsCoordinator
from .entity import device_info
from .ptz import DvsPtzPresetSelect, ptz_enabled


async def async_setup_entry(hass: HomeAssistant, entry: DvsConfigEntry,
                            async_add_entities: AddEntitiesCallback) -> None:
    entities = [DvsSelect(entry, kind) for kind in ("lamp_mode", "infrared_mode", "detection_type")
                if kind in entry.runtime_data.api.capabilities]
    if ptz_enabled(entry):
        entities.append(DvsPtzPresetSelect(entry))
    async_add_entities(entities)


OPTIONS = {"lamp_mode": (list(LAMP_MODES), "mdi:lightbulb-night"),
           "infrared_mode": (list(INFRARED_MODES), "mdi:theme-light-dark"),
           "detection_type": (list(DETECTION_TYPES), "mdi:account-search")}


class DvsSelect(CoordinatorEntity[DvsCoordinator], SelectEntity):
    _attr_has_entity_name = True

    def __init__(self, entry: DvsConfigEntry, kind: str) -> None:
        super().__init__(entry.runtime_data)
        self.kind = kind
        self._attr_unique_id = f"{entry.entry_id}_{kind}"
        self._attr_translation_key = kind
        self._attr_options, self._attr_icon = OPTIONS[kind]
        if kind == "detection_type":
            self._attr_entity_category = EntityCategory.CONFIG
        self._attr_device_info = device_info(entry)

    @property
    def available(self) -> bool:
        return super().available and (
            self.kind != "infrared_mode" or self.coordinator.data.lamp_mode in (None, "normal")
        ) and getattr(self.coordinator.data, self.kind) is not None

    @property
    def current_option(self) -> str:
        return getattr(self.coordinator.data, self.kind)

    async def async_select_option(self, option: str) -> None:
        try:
            if self.kind == "detection_type":
                state = await self.coordinator.api.set_detection_type(option)
            else:
                state = await self.coordinator.api.set_mode(self.kind, option)
        except (CameraError, ValueError) as err:
            await self.coordinator.async_request_refresh()
            raise HomeAssistantError(str(err)) from err
        self.coordinator.async_set_updated_data(state)
