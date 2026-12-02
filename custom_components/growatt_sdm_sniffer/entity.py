"""Common push-based Home Assistant entity behavior."""

from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .coordinator import CaptureCoordinator


class CaptureEntity(Entity):
    """Subscribe to capture snapshots without polling."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, capture: CaptureCoordinator, key: str, name: str) -> None:
        self.capture = capture
        self._attr_unique_id = f"{capture.entry.entry_id}_{key}"
        self._attr_name = name
        self._attr_device_info = capture.device_info

    async def async_added_to_hass(self) -> None:
        """Listen until this entity is removed."""
        self.async_on_remove(async_dispatcher_connect(
            self.hass, self.capture.signal, self.async_write_ha_state,
        ))

