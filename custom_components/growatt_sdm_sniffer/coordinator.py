"""Home Assistant lifecycle, reconnects, and capture state."""

import asyncio
from collections import Counter, deque
from dataclasses import asdict
from datetime import datetime
import logging
from time import monotonic

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util.dt import utcnow

from .const import DEFAULTS, DOMAIN, FRAME_EVENT
from .modbus_parser import Frame, RTUParser
from .observations import Observations
from .register_definitions import DOCUMENTED_WORDS, INPUTS, reference
from .transport import open_capture

_LOGGER = logging.getLogger(__name__)


class CaptureCoordinator:
    """Own one connection and publish snapshots of observations."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.settings = {**DEFAULTS, **entry.data, **entry.options}
        self.slave = self.settings["slave"]
        self.signal = f"{DOMAIN}_{entry.entry_id}"
        self.device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="SDM630 V3",
            manufacturer="Eastron", model="SDM630 V3",
        )
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self.inventory = Observations(self.settings["byte_order"], self.settings["word_order"])
        self.frames: deque[dict] = deque(maxlen=256)
        self.transactions: deque[dict] = deque(maxlen=128)
        self.counters: Counter[str] = Counter()
        self.connected = False
        self.last_frame: datetime | None = None
        self.last_response: datetime | None = None
        self.last_communication: datetime | None = None
        self.connection_error: str | None = None
        self.recent: dict[str, float] = {}
        self.measurements: dict[str, tuple[float | None, float]] = {}
        self.live_words: dict[str, float] = {}
        self.unknown: set[str] = set()
        self.selected: list[str] = []
        self._task: asyncio.Task | None = None
        self._next_update = 0.0
        self._dirty = False
        self._save_pending = False

    async def async_restore(self) -> None:
        """Restore inventory and entity selection without restoring live measurements."""
        saved = await self.store.async_load() or {}
        self.inventory.records = saved.get("registers", {})
        self.selected = list(saved.get("selected", []))
        for key in self.inventory.records:
            self._track_unknown(key)
        self._dirty = self.selected != saved.get("selected", [])

    def start(self) -> None:
        """Start the background receiver."""
        self._task = self.entry.async_create_background_task(self.hass, self._run(), self.signal)

    async def stop(self) -> None:
        """Close the current transport and commit any pending inventory changes."""
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if self._dirty:
            await self.store.async_save(self._stored())

    def _stored(self) -> dict:
        self._save_pending = False
        self._dirty = False
        return {"registers": self.inventory.records, "selected": self.selected}

    def fresh(self, tick: float | None) -> bool:
        """Check whether an observation is current on this connection."""
        return self.connected and tick is not None and monotonic() - tick < self.settings["stale_after"]

    @property
    def capture_status(self) -> str:
        """Summarize evidence of successful capture from both directions."""
        if not self.connected:
            return "disconnected"
        if self.fresh(self.recent.get("matched")):
            return "paired"
        request = self.fresh(self.recent.get("request"))
        response = self.fresh(self.recent.get("response"))
        if request and response:
            return "unpaired"
        if request:
            return "requests_only"
        if response:
            return "responses_only"
        if self.fresh(self.recent.get("bytes")):
            return "no_matching_traffic"
        return "waiting_for_traffic"

    def selected_unknown(self) -> list[str]:
        """Return the stable subset eligible for dynamic entities."""
        if not self.settings["discover"]:
            return []
        return [key for key in self.selected if key in self.unknown][:self.settings["unknown_limit"]]

    def _track_unknown(self, key: str) -> None:
        register = self.inventory.records[key]
        if register["slave"] != self.slave or not register["responses"]:
            return
        if register["table"] == "input" and register["offset"] in DOCUMENTED_WORDS:
            return
        if key in self.unknown:
            return
        self.unknown.add(key)
        # Save a stable first-observed selection even while entity exposure is disabled.
        prefix = f"{self.slave}:"
        count = sum(item.startswith(prefix) for item in self.selected)
        if count < self.settings["unknown_limit"] and key not in self.selected:
            self.selected.append(key)

    def _publish(self, now: float, *, force: bool = False) -> None:
        if force or now >= self._next_update:
            self._next_update = now + 1
            async_dispatcher_send(self.hass, self.signal)

    async def _run(self) -> None:
        delay = 1
        while True:
            try:
                await self._receive()
            except (OSError, EOFError, ValueError, TimeoutError) as err:
                self.connection_error = f"{type(err).__name__}: {err}"
                self.counters["transport_errors"] += 1
                _LOGGER.debug("Capture connection failed", exc_info=True)
            finally:
                if self.recent.get("bytes") is not None:
                    delay = 1
                self.connected = False
                self.recent.clear()
                self.live_words.clear()
                self.measurements.clear()
                self._publish(monotonic(), force=True)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    async def _receive(self) -> None:
        bits = 1 + self.settings["databits"] + (self.settings["parity"] != "N") + float(self.settings["stopbits"])
        baud = self.settings["baudrate"]
        wire_gap = 0.00175 if baud > 19200 else 3.5 * bits / baud
        # Host deliveries are buffered. Never apply the wire gap directly to chunk arrival times.
        gap = max(wire_gap, 0.1 if self.settings["connection"] == "usb" else 0.5)
        parser = RTUParser(gap=gap)
        async with open_capture(self.settings) as reader:
            self.connected = True
            self.connection_error = None
            self._publish(monotonic(), force=True)
            try:
                while True:
                    try:
                        async with asyncio.timeout(gap if parser.buffer else 0.5):
                            chunk = await reader.read(4096)
                    except TimeoutError:
                        chunk = None
                    now = monotonic()
                    if chunk == b"":
                        raise EOFError("Capture stream closed")
                    if chunk:
                        self.recent["bytes"] = now
                        frames = parser.feed(chunk, now)
                    else:
                        frames = parser.idle(now)
                    self._consume(parser, frames, now)
            finally:
                now = monotonic()
                self._consume(parser, parser.idle(now, force=True), now)

    def _consume(self, parser: RTUParser, frames: list[Frame], now: float) -> None:
        for frame in frames:
            self._frame(frame, now, utcnow())
        self.counters["request_timeouts"] += parser.timeouts.count(self.slave)
        parser.timeouts.clear()
        if self._dirty and not self._save_pending:
            self._save_pending = True
            self.store.async_delay_save(self._stored, 10)
        self._publish(now)

    def _frame(self, frame: Frame, now: float, timestamp: datetime) -> None:
        stamp = timestamp.isoformat()
        details = asdict(frame)
        del details["raw"]
        details["hex"] = frame.raw.hex(" ").upper()
        details["timestamp"] = stamp
        details["raw_registers"] = [f"0x{value:04X}" for value in frame.words]
        table = 4 if frame.function == 4 else 3
        if frame.start is not None:
            details["register_range"] = [
                reference(table, frame.start),
                reference(table, frame.start + frame.count - 1),
            ]
        details["interpretations"] = [
            self.inventory.interpret(frame.words[index:index + 2])
            for index in range(len(frame.words))
        ]
        self.last_frame = timestamp
        self.counters["total_frames"] += 1
        if frame.crc_ok:
            self.counters["valid_frames"] += 1
        if frame.issue:
            self.counters[frame.issue] += 1
        if frame.crc_ok and frame.slave == self.slave:
            self.last_communication = timestamp
            if frame.direction in ("master_to_slave", "ambiguous_echo"):
                self.recent["request"] = now
            if frame.direction == "slave_to_master":
                self.recent["response"] = now
                if frame.issue is None:
                    self.recent["matched"] = now
                    self.last_response = timestamp
        if frame.crc_ok and frame.issue is None and frame.start is not None and frame.slave:
            self._dirty = True
            for key in self.inventory.record(frame, stamp):
                self._track_unknown(key)
                if frame.slave == self.slave:
                    self.live_words[key] = now
            if frame.direction == "slave_to_master":
                self.transactions.append(details)
        if (self.settings["mode"] == "meter" and frame.slave == self.slave
                and frame.function == 4 and frame.direction == "slave_to_master"
                and frame.issue is None):
            decoded = {}
            for item in INPUTS:
                index = item.address - frame.start
                if 0 <= index < len(frame.words) - 1:
                    value = details["interpretations"][index]["float32"]
                    self.measurements[item.key] = value, now
                    decoded[item.key] = value
            details["measurements"] = decoded
        self.frames.append(details)
        if self.settings["debug"]:
            self.hass.bus.async_fire(FRAME_EVENT, {"entry_id": self.entry.entry_id, **details})
            _LOGGER.debug("Captured RTU %s", details)

    @property
    def communication_errors(self) -> int:
        """Count transport errors, timeouts, framing failures and unusable replies."""
        return sum(self.counters[key] for key in (
            "transport_errors", "request_timeouts", "crc_error", "incomplete_or_unframed",
            "malformed", "exception", "unmatched_response", "unmatched_exception",
        ))

