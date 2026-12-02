"""Meter measurements and passive-capture diagnostics."""

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import CaptureCoordinator
from .entity import CaptureEntity
from .register_definitions import INPUTS, Register

DIAGNOSTICS = (
    ("capture_status", "Capture status", None),
    ("last_frame", "Last received frame", None),
    ("last_response", "Last successful response", SensorDeviceClass.TIMESTAMP),
    ("last_communication", "Last meter communication", SensorDeviceClass.TIMESTAMP),
    ("total_frames", "Total frames received", None),
    ("valid_frames", "Valid frames", None),
    ("crc_error", "CRC errors", None),
    ("incomplete_or_unframed", "Incomplete or unframed data", None),
    ("unknown", "Unknown registers", None),
    ("communication_errors", "Communication errors", None),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add_entities: AddEntitiesCallback) -> None:
    """Register standard sensors and subscribe to newly discovered words."""
    capture = entry.runtime_data
    add_entities([Diagnostic(capture, *description) for description in DIAGNOSTICS])
    if capture.settings["mode"] == "meter":
        add_entities([Measurement(capture, item) for item in INPUTS])
    added: set[str] = set()

    @callback
    def add_discovered() -> None:
        new = [key for key in capture.selected_unknown() if key not in added]
        if new:
            added.update(new)
            add_entities([DiscoveredRegister(capture, key) for key in new])

    entry.async_on_unload(async_dispatcher_connect(hass, capture.signal, add_discovered))
    add_discovered()


class Measurement(CaptureEntity, SensorEntity):
    """A documented reading, available only while freshly observed."""

    def __init__(self, capture: CaptureCoordinator, register: Register) -> None:
        super().__init__(capture, register.key, register.name)
        self.key = register.key
        if register.device_class is not None:
            self._attr_device_class = SensorDeviceClass(register.device_class)
        self._attr_state_class = SensorStateClass(register.state_class)
        self._attr_native_unit_of_measurement = register.unit
        self._attr_suggested_display_precision = register.precision

    @property
    def native_value(self) -> float | None:
        """Return the most recent complete finite value."""
        return self.capture.measurements.get(self.key, (None, None))[0]

    @property
    def available(self) -> bool:
        """Make stale or unobserved values unavailable."""
        return self.native_value is not None and self.capture.fresh(self.capture.measurements[self.key][1])


class Diagnostic(CaptureEntity, SensorEntity):
    """A transport or parser diagnostic."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, capture: CaptureCoordinator, key: str, name: str,
                 device_class: SensorDeviceClass | None) -> None:
        super().__init__(capture, key, name)
        self.key = key
        self._attr_device_class = device_class
        if key == "last_frame":
            self._attr_entity_registry_enabled_default = False

    @property
    def native_value(self) -> str | int | datetime | None:
        """Keep frame state short enough for Home Assistant's state field."""
        if self.key == "last_frame":
            return self.capture.frames[-1]["hex"][:252] if self.capture.frames else None
        if self.key == "unknown":
            return len(self.capture.unknown)
        if self.key in ("capture_status", "last_response", "last_communication", "communication_errors"):
            return getattr(self.capture, self.key)
        return self.capture.counters[self.key]

    @property
    def extra_state_attributes(self) -> dict | None:
        """Expose metadata for the last raw frame and capture status."""
        if self.key == "last_frame":
            return dict(self.capture.frames[-1]) if self.capture.frames else None
        return None


class DiscoveredRegister(CaptureEntity, SensorEntity):
    """An observed raw word with explicitly speculative interpretations."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, capture: CaptureCoordinator, key: str) -> None:
        register = capture.inventory.records[key]
        super().__init__(capture, f"register_{key.replace(':', '_')}", f"Register {register['reference']}")
        self.key = key

    @property
    def available(self) -> bool:
        """Require a fresh observation from the active connection."""
        return self.capture.fresh(self.capture.live_words.get(self.key))

    @property
    def native_value(self) -> str:
        """Show the unmodified wire-order word."""
        return f"0x{self.capture.inventory.records[self.key]['raw'][0]:04X}"

    @property
    def extra_state_attributes(self) -> dict:
        """Show possible numeric interpretations and query counts."""
        details = self.capture.inventory.details(self.capture.inventory.records[self.key])
        return {key: value for key, value in details.items() if key != "history"}

