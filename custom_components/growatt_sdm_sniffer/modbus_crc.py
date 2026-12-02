"""CRC-16/Modbus for captured RTU frames."""


def crc16(data: bytes) -> int:
    """Return the Modbus CRC as an integer (low byte is first on the wire)."""
    crc = 0xFFFF
    for byte in data:
        crc = update_crc(crc, byte)
    return crc


def update_crc(crc: int, byte: int) -> int:
    """Update an in-progress CRC with one byte."""
    crc ^= byte
    for _ in range(8):
        crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


def valid_crc(frame: bytes) -> bool:
    """Check the trailing little-endian checksum."""
    return len(frame) >= 4 and crc16(frame) == 0

