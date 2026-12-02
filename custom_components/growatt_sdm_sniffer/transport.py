"""Receive-only USB serial and transparent TCP stream connections."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any


@asynccontextmanager
async def open_capture(settings: Mapping[str, Any]) -> AsyncIterator[asyncio.StreamReader]:
    """Yield only a reader. The underlying transport is held for shutdown."""
    async with asyncio.timeout(10):
        if settings["connection"] == "usb":
            import serialx

            try:
                reader, writer = await serialx.open_serial_connection(
                    url=settings["device"], baudrate=settings["baudrate"],
                    parity=serialx.Parity(settings["parity"]),
                    stopbits=serialx.StopBits(float(settings["stopbits"])),
                    byte_size=settings["databits"], xonxoff=False, rtscts=False,
                    dsrdtr=False, exclusive=True,
                    # The combined pin options also support older Core serialx pins.
                    rtsdtr_on_open=serialx.PinState.LOW,
                    rtsdtr_on_close=serialx.PinState.LOW,
                )
            except serialx.SerialException as err:
                raise OSError(str(err)) from err
        else:
            reader, writer = await asyncio.open_connection(settings["host"], settings["port"])
    try:
        yield reader
    finally:
        writer.close()
        try:
            async with asyncio.timeout(2):
                await writer.wait_closed()
        except (OSError, TimeoutError):
            pass

