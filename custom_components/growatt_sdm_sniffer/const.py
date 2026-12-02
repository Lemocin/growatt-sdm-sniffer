"""Configuration and limits for the passive sniffer."""

DOMAIN = "growatt_sdm_sniffer"
FRAME_EVENT = f"{DOMAIN}_frame"
DEFAULTS = {
    "connection": "usb", "device": "/dev/ttyUSB0", "host": "", "port": 8899,
    "baudrate": 9600, "parity": "E", "stopbits": "1", "databits": 8, "slave": 1,
    "mode": "meter", "byte_order": "big", "word_order": "big",
    "debug": False, "discover": False, "unknown_limit": 24, "stale_after": 60,
}

