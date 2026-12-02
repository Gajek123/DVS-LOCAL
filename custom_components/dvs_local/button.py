"""PTZ buttons (only for pan/tilt cameras)."""
from .ptz import BUTTONS, DvsPtzButton, ptz_enabled


async def async_setup_entry(hass, entry, async_add_entities):
    if ptz_enabled(entry):
        async_add_entities(DvsPtzButton(entry, key) for key in BUTTONS)
