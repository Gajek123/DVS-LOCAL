"""DVS Local illumination integration."""
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import CameraApi
from .coordinator import DvsCoordinator

PLATFORMS = [Platform.SELECT]
type DvsConfigEntry = ConfigEntry[DvsCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: DvsConfigEntry) -> bool:
    api = CameraApi(async_get_clientsession(hass), **entry.data)
    coordinator = DvsCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DvsConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
