"""Receive-only USB serial and transparent TCP stream connections."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any


def _open_serial(settings: Mapping[str, Any]) -> Any:
    import serial

    port = serial.Serial(
        baudrate=settings["baudrate"], parity=settings["parity"],
        stopbits=float(settings["stopbits"]), bytesize=settings["databits"],
        xonxoff=False, rtscts=False, dsrdtr=False, exclusive=True,
    )
    port.port = settings["device"]
    port.rts = False
    port.dtr = False
    port.open()
    return port


@asynccontextmanager
async def open_capture(settings: Mapping[str, Any]) -> AsyncIterator[asyncio.StreamReader]:
    """Yield only a reader. The underlying transport is held for shutdown."""
    if settings["connection"] == "usb":
        import serial_asyncio

        loop = asyncio.get_running_loop()
        opening = loop.run_in_executor(None, _open_serial, settings)
        try:
            port = await asyncio.shield(opening)
        except asyncio.CancelledError:
            def close_after_open(result: asyncio.Future) -> None:
                if not result.cancelled() and result.exception() is None:
                    loop.run_in_executor(None, result.result().close)

            opening.add_done_callback(close_after_open)
            raise
        reader = asyncio.StreamReader()
        protocol = asyncio.StreamReaderProtocol(reader)
        try:
            transport, _ = await serial_asyncio.connection_for_serial(loop, lambda: protocol, port)
        except BaseException:
            await loop.run_in_executor(None, port.close)
            raise
        writer = asyncio.StreamWriter(transport, protocol, reader, loop)
    else:
        async with asyncio.timeout(10):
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

