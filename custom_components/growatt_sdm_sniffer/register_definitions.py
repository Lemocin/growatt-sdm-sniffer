"""Documented SDM630 Modbus V1.8 offsets, plus generic register interpretation."""

from dataclasses import dataclass
import math
import struct


@dataclass(frozen=True)
class Register:
    """One documented IEEE754 value in the input register table."""

    address: int
    key: str
    name: str
    device_class: str
    unit: str | None
    precision: int = 2
    state_class: str = "measurement"


INPUTS = (
    Register(0x00, "voltage_l1", "Voltage L1", "voltage", "V"),
    Register(0x02, "voltage_l2", "Voltage L2", "voltage", "V"),
    Register(0x04, "voltage_l3", "Voltage L3", "voltage", "V"),
    Register(0x06, "current_l1", "Current L1", "current", "A", 3),
    Register(0x08, "current_l2", "Current L2", "current", "A", 3),
    Register(0x0A, "current_l3", "Current L3", "current", "A", 3),
    Register(0x0C, "power_l1", "Active power L1", "power", "W", 1),
    Register(0x0E, "power_l2", "Active power L2", "power", "W", 1),
    Register(0x10, "power_l3", "Active power L3", "power", "W", 1),
    Register(0x34, "power", "Total active power", "power", "W", 1),
    Register(0x38, "apparent_power", "Total apparent power", "apparent_power", "VA", 1),
    Register(0x3C, "reactive_power", "Total reactive power", "reactive_power", "var", 1),
    Register(0x3E, "power_factor", "Total power factor", "power_factor", None, 3),
    Register(0x46, "frequency", "Frequency", "frequency", "Hz"),
    Register(0x48, "import_energy", "Import active energy", "energy", "kWh", 3, "total_increasing"),
    Register(0x4A, "export_energy", "Export active energy", "energy", "kWh", 3, "total_increasing"),
    Register(0x4C, "import_reactive_energy", "Import reactive energy", "reactive_energy", "kvarh", 3, "total_increasing"),
    Register(0x4E, "export_reactive_energy", "Export reactive energy", "reactive_energy", "kvarh", 3, "total_increasing"),
    Register(0x156, "total_energy", "Total active energy", "energy", "kWh", 3, "total_increasing"),
)
DOCUMENTED_WORDS = frozenset(offset for item in INPUTS for offset in (item.address, item.address + 1))


def reference(table: int, offset: int) -> str:
    """Return conventional five-digit references, or extended six-digit references."""
    base = 3 if table == 4 else 4
    if offset < 9999:
        return str(base * 10000 + offset + 1)
    return str(base * 100000 + offset + 1)


def interpretations(raw: tuple[int, ...], byte_order: str, word_order: str) -> dict:
    """Interpret one word and, when available, a pair from one transaction."""
    data = [item.to_bytes(2, byte_order) for item in raw[:2]]
    result = {
        "uint16": int.from_bytes(data[0], "big"),
        "int16": int.from_bytes(data[0], "big", signed=True),
    }
    if len(data) == 2:
        if word_order == "little":
            data.reverse()
        pair = b"".join(data)
        value = struct.unpack(">f", pair)[0]
        result.update(
            uint32=int.from_bytes(pair, "big"),
            int32=int.from_bytes(pair, "big", signed=True),
            float32=value if math.isfinite(value) else None,
        )
    return result

