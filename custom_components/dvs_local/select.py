"""Native Home Assistant select entities."""
from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import DvsConfigEntry
from .api import CameraError
from .const import DOMAIN, INFRARED_MODES, LAMP_MODES
from .coordinator import DvsCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: DvsConfigEntry,
                            async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities(DvsSelect(entry, kind) for kind in ("lamp_mode", "infrared_mode"))


class DvsSelect(CoordinatorEntity[DvsCoordinator], SelectEntity):
    _attr_has_entity_name = True

    def __init__(self, entry: DvsConfigEntry, kind: str) -> None:
        super().__init__(entry.runtime_data)
        self.kind = kind
        self._attr_unique_id = f"{entry.entry_id}_{kind}"
        self._attr_translation_key = kind
        self._attr_options = list(LAMP_MODES if kind == "lamp_mode" else INFRARED_MODES)
        self._attr_icon = "mdi:lightbulb-night" if kind == "lamp_mode" else "mdi:theme-light-dark"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name=entry.title,
            manufacturer="DVS / OEM", model="Hi3510 CGI",
            configuration_url=str(self.coordinator.api.base_url),
        )

    @property
    def available(self) -> bool:
        return super().available and (
            self.kind == "lamp_mode" or self.coordinator.data.lamp_mode == "normal"
        )

    @property
    def current_option(self) -> str:
        return getattr(self.coordinator.data, self.kind)

    async def async_select_option(self, option: str) -> None:
        try:
            state = await self.coordinator.api.set_mode(self.kind, option)
        except CameraError as err:
            await self.coordinator.async_request_refresh()
            raise HomeAssistantError(str(err)) from err
        self.coordinator.async_set_updated_data(state)
