"""Capture link diagnostics."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import CaptureEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add_entities: AddEntitiesCallback) -> None:
    """Add the capture transport connectivity indicator."""
    add_entities([Connection(entry.runtime_data, "connection", "RS485 capture connection")])


class Connection(CaptureEntity, BinarySensorEntity):
    """Whether the USB device or TCP connection is open."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        """Return whether the capture endpoint is connected."""
        return self.capture.connected

