"""Allowlisted diagnostics: no credentials, IPs, serials or webhook URL."""
from dataclasses import asdict


async def async_get_config_entry_diagnostics(hass, entry):
    coordinator = entry.runtime_data
    motion = coordinator.motion
    return {
        "integration_version": "0.3.0",
        "capabilities": sorted(coordinator.api.capabilities),
        "state": asdict(coordinator.data),
        "last_update_success": coordinator.last_update_success,
        "motion": {
            "status": motion.status if motion else "not_configured",
            "subscription_active": motion.active if motion else False,
            "event_received": motion.last_event is not None if motion else False,
            "error_code": motion.error_code if motion else None,
            "phase": motion.phase if motion else None,
            "onvif_port": motion.port if motion else None,
        },
        "media": {
            "rtsp_port": coordinator.media.rtsp_port,
            "stream_profile": entry.options.get("stream_profile", "sub"),
        },
    }
