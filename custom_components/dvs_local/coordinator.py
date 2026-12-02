"""Poll each camera independently."""
from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import CameraApi, CameraAuthError, CameraError, CameraState


class DvsCoordinator(DataUpdateCoordinator[CameraState]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: CameraApi) -> None:
        super().__init__(hass, logging.getLogger(__name__), name="DVS Local",
                         config_entry=entry, update_interval=timedelta(seconds=30))
        self.api = api
        self.motion = None
        self.media = None

    async def _async_update_data(self) -> CameraState:
        try:
            return await self.api.read()
        except CameraAuthError as err:
            raise ConfigEntryAuthFailed("Camera credentials rejected") from err
        except CameraError as err:
            raise UpdateFailed(str(err)) from err
