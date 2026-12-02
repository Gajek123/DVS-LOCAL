"""Allowlisted diagnostics: no credentials, IPs, serials or webhook URL."""
from dataclasses import asdict


async def async_get_config_entry_diagnostics(hass, entry):
    coordinator = entry.runtime_data
    motion = coordinator.motion
    return {
        "integration_version": "0.5.0",
        "capabilities": sorted(coordinator.api.capabilities),
        "onvif_settings": dict(coordinator.api.onvif),
        "onvif_settings_unreadable_at_setup": coordinator.api.onvif_unreadable,
        "ptz_detected": "ptz" in coordinator.api.capabilities,
        "ptz_mode_option": entry.options.get("ptz_mode", "auto"),
        "motor_settings": dict(coordinator.api.motor),
        "state": asdict(coordinator.data),
        "last_update_success": coordinator.last_update_success,
        "motion": {
            "status": motion.status if motion else "not_configured",
            "subscription_active": motion.active if motion else False,
            "event_received": motion.last_event is not None if motion else False,
            "error_code": motion.error_code if motion else None,
            "phase": motion.phase if motion else None,
            "mode": motion.mode if motion else None,
            "motion_mode_option": entry.options.get("motion_mode", "auto"),
            "onvif_port": motion.port if motion else None,
            "notifications_received": motion.notifications_received if motion else 0,
            "notifications_ignored": motion.notifications_ignored if motion else 0,
            "notification_error": motion.notification_error if motion else None,
            "synchronization": motion.synchronization if motion else None,
        },
        "media": {
            "rtsp_port": coordinator.media.rtsp_port,
            "stream_profile": entry.options.get("stream_profile", "sub"),
        },
    }
