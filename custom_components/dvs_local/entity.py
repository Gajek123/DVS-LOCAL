"""Shared device identity; preserves version 0.1 entity IDs."""
from homeassistant.helpers.entity import DeviceInfo

from .const import DOMAIN


def device_info(entry):
    coordinator = entry.runtime_data
    state = coordinator.data
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)}, name=entry.title,
        manufacturer="DVS / OEM", model=state.model or "Hi3510 CGI",
        sw_version=state.firmware, hw_version=state.hardware,
        configuration_url=str(coordinator.api.base_url),
    )
