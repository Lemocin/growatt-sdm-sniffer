"""Regression coverage for passive RTU framing, association and discovery."""

import struct
import unittest

from custom_components.growatt_sdm_sniffer.modbus_crc import crc16, valid_crc
from custom_components.growatt_sdm_sniffer.modbus_parser import RTUParser
from custom_components.growatt_sdm_sniffer.observations import Observations
from custom_components.growatt_sdm_sniffer.register_definitions import (
    DOCUMENTED_WORDS,
    INPUTS,
    interpretations,
    reference,
)


def adu(hex_payload: str) -> bytes:
    """Add the wire CRC to a fixture payload."""
    data = bytes.fromhex(hex_payload)
    return data + crc16(data).to_bytes(2, "little")


REQUEST = bytes.fromhex("01 04 00 00 00 02 71 CB")
REPLY = bytes.fromhex("01 04 04 43 66 33 34 1B 38")


class ProtocolTests(unittest.TestCase):
    def test_six_growatt_blocks_cover_all_named_measurements(self):
        requests = ((0x00, 18), (0x12, 18), (0x34, 12), (0x46, 12), (0xC8, 6), (0x156, 4))
        traffic = bytearray()
        for start, count in requests:
            request = struct.pack(">BBHH", 2, 4, start, count)
            # Use the offset as a distinguishable synthetic reading in every slot.
            words = b"".join(struct.pack(">f", address) for address in range(start, start + count, 2))
            reply = bytes((2, 4, len(words))) + words
            traffic.extend(adu(request.hex()) + adu(reply.hex()))
        readings = {}
        raw_words = set()
        for frame in RTUParser().feed(bytes(traffic), 0):
            if frame.direction != "slave_to_master":
                continue
            self.assertIsNone(frame.issue)
            raw_words.update(range(frame.start, frame.start + frame.count))
            for item in INPUTS:
                index = item.address - frame.start
                if 0 <= index < len(frame.words) - 1:
                    readings[item.key] = interpretations(frame.words[index:index + 2], "big", "big")["float32"]
        self.assertEqual(len(readings), 33)
        self.assertEqual(readings, {item.key: float(item.address) for item in INPUTS})
        self.assertEqual(raw_words - DOCUMENTED_WORDS, {0x36, 0x37, 0x3A, 0x3B})

    def test_growatt_energy_block_for_meter_two(self):
        request = bytes.fromhex("02 04 00 46 00 0C 11 E9")
        # Replay the observed block layout with synthetic energy values.
        payload = struct.pack(">6f", 50.0, 1000.25, 2000.5, 0, 0, 0)
        reply = adu((bytes((2, 4, len(payload))) + payload).hex())
        response = RTUParser().feed(request + reply, 0)[-1]
        self.assertIsNone(response.issue)
        self.assertEqual((response.slave, response.start, response.count), (2, 0x46, 12))
        energy = {}
        for item in INPUTS:
            if item.key in ("import_energy", "export_energy"):
                index = item.address - response.start
                energy[item.key] = interpretations(response.words[index:index + 2], "big", "big")["float32"]
        self.assertEqual(energy, {"import_energy": 1000.25, "export_energy": 2000.5})

    def test_reference_crc(self):
        self.assertEqual(crc16(b"123456789"), 0x4B37)
        self.assertTrue(valid_crc(REQUEST))
        self.assertTrue(valid_crc(REPLY))
        self.assertFalse(valid_crc(REPLY[:-1] + b"\0"))

    def test_every_split_and_coalesced_reads(self):
        joined = REQUEST + REPLY + REQUEST + REPLY
        for split in range(len(joined) + 1):
            with self.subTest(split=split):
                parser = RTUParser()
                frames = parser.feed(joined[:split], 0) + parser.feed(joined[split:], .01)
                self.assertEqual([frame.raw for frame in frames], [REQUEST, REPLY] * 2)
                self.assertEqual([frame.direction for frame in frames],
                                 ["master_to_slave", "slave_to_master"] * 2)
                self.assertEqual(frames[1].words, (0x4366, 0x3334))
                self.assertEqual((frames[1].start, frames[1].count), (0, 2))

    def test_fragments_delayed_across_host_gap(self):
        parser = RTUParser()
        parser.feed(REQUEST, 0)
        self.assertEqual(parser.feed(REPLY[:8], .01), [])
        self.assertEqual(parser.idle(.2), [])
        self.assertEqual(parser.feed(REPLY[8:], .4)[0].start, 0)

    def test_crc_failure_resynchronizes_to_next_packet(self):
        fast = RTUParser()
        broken = REQUEST[:-1] + bytes([REQUEST[-1] ^ 1])
        self.assertEqual(fast.feed(broken + REQUEST + REPLY, 0), [])
        frames = fast.idle(.2)
        self.assertEqual([frame.issue for frame in frames], ["crc_error", None, None])
        self.assertEqual(frames[-1].start, 0)

    def test_incomplete_reply_times_out(self):
        parser = RTUParser()
        parser.feed(REQUEST + REPLY[:4], 0)
        self.assertEqual(parser.idle(1.1), [])
        self.assertEqual(parser.timeouts, [1])
        self.assertEqual(parser.idle(2.1)[0].issue, "incomplete_or_unframed")
        frame = parser.feed(REPLY, 2.2)[0]
        self.assertEqual(frame.issue, "unmatched_response")
        self.assertIsNone(frame.start)

    def test_unmatched_reply_retains_words_without_an_offset(self):
        frame = RTUParser().feed(REPLY, 0)[0]
        self.assertEqual(frame.direction, "slave_to_master")
        self.assertEqual(frame.words, (0x4366, 0x3334))
        self.assertEqual(frame.issue, "unmatched_response")
        self.assertEqual(Observations("big", "big").record(frame, "time"), set())

    def test_different_slave_and_wrong_count(self):
        parser = RTUParser()
        parser.feed(REQUEST, 0)
        self.assertEqual(parser.feed(adu("02 04 04 43 66 33 34"), .1)[0].issue, "unmatched_response")
        wrong_count = parser.feed(adu("01 04 02 43 66"), .2)[0]
        self.assertEqual(wrong_count.issue, "unmatched_response")
        self.assertIsNone(wrong_count.start)
        self.assertEqual(parser.feed(REPLY, .3)[0].issue, "unmatched_response")

    def test_holding_read_and_exception(self):
        parser = RTUParser()
        frames = parser.feed(adu("11 03 12 34 00 01") + adu("11 03 02 AB CD"), 0)
        self.assertEqual((frames[-1].slave, frames[-1].start, frames[-1].words), (17, 0x1234, (0xABCD,)))
        frames = parser.feed(REQUEST + adu("01 84 02"), 0.1)
        self.assertEqual((frames[-1].start, frames[-1].exception, frames[-1].issue), (0, 2, "exception"))

    def test_single_and_multiple_register_writes(self):
        echo = adu("01 06 00 2A FF 9C")
        request = adu("01 10 00 2B 00 02 04 42 F6 00 00")
        reply = adu("01 10 00 2B 00 02")
        frames = RTUParser().feed(echo * 2 + request + reply, 0)
        self.assertEqual([frame.direction for frame in frames],
                         ["ambiguous_echo", "slave_to_master", "master_to_slave", "slave_to_master"])
        self.assertEqual(frames[1].words, (0xFF9C,))
        self.assertEqual(frames[-1].words, (0x42F6, 0))
        registry = Observations("big", "big")
        for frame in frames:
            registry.record(frame, "2026-01-01T00:00:00+00:00")
        self.assertEqual(registry.details(registry.records["1:3:43"])["interpretations"]["float32"], 123.0)

    def test_broadcast_and_unmatched_write_ack(self):
        parser = RTUParser()
        broadcast = parser.feed(adu("00 06 00 2A AB CD"), 0)[0]
        self.assertEqual(broadcast.direction, "master_to_slave")
        unmatched = parser.feed(adu("01 10 00 2B 00 02"), 0)[0]
        self.assertEqual(unmatched.issue, "unmatched_response")
        self.assertEqual(unmatched.words, ())
        self.assertEqual(parser.timeouts, [])

    def test_unknown_function_is_kept_after_idle(self):
        parser = RTUParser()
        unknown = adu("01 08 00 00 12 34")
        parser.feed(unknown + REQUEST + REPLY, 0)
        frames = parser.idle(.2)
        self.assertEqual(frames[0].raw, unknown)
        self.assertEqual(frames[0].issue, "unsupported_function")
        self.assertEqual(frames[-1].start, 0)


class DecodingTests(unittest.TestCase):
    def test_all_orderings_preserve_wire_words(self):
        for raw, byte, word in [
            ((0x42F6, 0), "big", "big"), ((0xF642, 0), "little", "big"),
            ((0, 0x42F6), "big", "little"), ((0, 0xF642), "little", "little"),
        ]:
            with self.subTest(raw=raw):
                result = interpretations(raw, byte, word)
                self.assertEqual(result["float32"], 123.0)
                self.assertEqual(result["uint32"], 0x42F60000)
        self.assertEqual(interpretations((0xFFFF, 0xFF9C), "big", "big")["int32"], -100)
        self.assertEqual(interpretations((0xFF9C,), "big", "big")["int16"], -100)
        self.assertIsNone(interpretations((0x7F80, 0), "big", "big")["float32"])

    def test_address_conventions(self):
        self.assertEqual(reference(4, 0), "30001")
        self.assertEqual(reference(3, 0), "40001")
        self.assertEqual(reference(4, 0x156), "30343")
        self.assertEqual(reference(4, 65535), "365536")

    def test_inventory_counts_history_and_no_cross_packet_pair(self):
        parser = RTUParser()
        registry = Observations("big", "big")
        traffic = REQUEST + REPLY + REQUEST + REPLY + REQUEST + adu("01 04 04 43 66 33 35")
        for index, frame in enumerate(parser.feed(traffic, 0)):
            registry.record(frame, f"2026-01-01T00:00:{index:02d}+00:00")
        first = registry.details(registry.records["1:4:0"])
        second = registry.details(registry.records["1:4:1"])
        self.assertEqual(first["queries"], 3)
        self.assertEqual(first["responses"], 3)
        self.assertEqual(first["average_queries_per_second"], 0.5)
        self.assertEqual(len(first["history"]), 2)
        self.assertEqual(first["raw"], [0x4366, 0x3335])
        self.assertNotIn("float32", second["interpretations"])

