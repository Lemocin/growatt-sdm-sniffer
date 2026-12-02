"""Receive-only checks against a real local TCP stream and an injected USB port."""

import asyncio
import sys
import types
import unittest
from unittest.mock import patch

from custom_components.growatt_sdm_sniffer.const import DEFAULTS
from custom_components.growatt_sdm_sniffer.transport import open_capture


class TransportTests(unittest.IsolatedAsyncioTestCase):
    loop_factory = asyncio.SelectorEventLoop

    async def test_tcp_receives_data_without_sending_payload(self):
        received = asyncio.get_running_loop().create_future()

        async def handler(reader, writer):
            writer.write(b"test bytes")
            await writer.drain()
            received.set_result(await reader.read())
            writer.close()
            await writer.wait_closed()

        async with await asyncio.start_server(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            settings = {**DEFAULTS, "connection": "tcp", "host": "127.0.0.1", "port": port}
            async with open_capture(settings) as reader:
                self.assertEqual(await asyncio.wait_for(reader.readexactly(10), 1), b"test bytes")
            self.assertEqual(await asyncio.wait_for(received, 1), b"")

    async def test_usb_deasserts_control_lines_and_only_receives(self):
        serial_calls = []

        class Serial:
            def __init__(self, **settings):
                serial_calls.append(settings)

            def open(self):
                serial_calls.append((self.port, self.rts, self.dtr))

            def close(self):
                serial_calls.append("closed")

        async def connect(loop, factory, port):
            protocol = factory()

            class Transport(asyncio.Transport):
                closed = False

                def close(self):
                    self.closed = True
                    port.close()
                    protocol.connection_lost(None)

                def is_closing(self):
                    return self.closed

            transport = Transport()
            protocol.connection_made(transport)
            protocol.data_received(b"USB bytes")
            return transport, protocol

        modules = {"serial": types.SimpleNamespace(Serial=Serial),
                   "serial_asyncio": types.SimpleNamespace(connection_for_serial=connect)}
        with patch.dict(sys.modules, modules):
            async with open_capture(DEFAULTS) as reader:
                self.assertEqual(await reader.readexactly(9), b"USB bytes")
        self.assertEqual(serial_calls, [
            dict(baudrate=9600, parity="E", stopbits=1.0, bytesize=8,
                 xonxoff=False, rtscts=False, dsrdtr=False, exclusive=True),
            ("/dev/ttyUSB0", False, False),
            "closed",
        ])

