"""Downloadable capture diagnostics from Home Assistant's integration menu."""

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    """Return bounded frame/transaction logs and the persistent register inventory."""
    capture = entry.runtime_data
    return {
        "settings": async_redact_data(capture.settings, {"device", "host"}),
        "capture_status": capture.capture_status,
        "connection_error": capture.connection_error.split(":")[0] if capture.connection_error else None,
        "counters": dict(capture.counters),
        "frames": list(capture.frames),
        "transactions": list(capture.transactions),
        "registers": {key: capture.inventory.details(value)
                      for key, value in capture.inventory.records.items()},
    }

