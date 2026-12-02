"""DVS Local illumination integration."""
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .api import CameraApi, CameraError, CameraAuthError
from .coordinator import DvsCoordinator
from .motion import DvsMotion
from .media import CameraMedia

PLATFORMS = [Platform.SELECT, Platform.NUMBER, Platform.SENSOR, Platform.BINARY_SENSOR, Platform.CAMERA, Platform.SWITCH, Platform.BUTTON]
type DvsConfigEntry = ConfigEntry[DvsCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: DvsConfigEntry) -> bool:
    api = CameraApi(async_get_clientsession(hass), **entry.data)
    try:
        await api.discover()
    except CameraAuthError as err:
        raise ConfigEntryAuthFailed("Camera credentials rejected") from err
    except CameraError as err:
        raise ConfigEntryNotReady("Camera unavailable") from err
    coordinator = DvsCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    coordinator.media = CameraMedia(api, entry.data['username'], entry.data['password'])
    await coordinator.media.discover()
    # Create motion entities unless ONVIF is known to be off: settings can be
    # unreadable while the camera boots, and the motion task re-checks them.
    if (api.onvif.get("ov_enable") == "1" or api.onvif_unreadable) and entry.options.get("enable_motion", True):
        coordinator.motion = DvsMotion(hass, entry, api)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if coordinator.motion:
        await coordinator.motion.start()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DvsConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded and entry.runtime_data.motion:
        await entry.runtime_data.motion.stop()
    return unloaded


async def _async_reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)
