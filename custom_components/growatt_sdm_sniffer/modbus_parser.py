"""Incrementally frame and correlate Modbus RTU observed on a shared bus."""

from dataclasses import dataclass

from .modbus_crc import update_crc, valid_crc

READS = (3, 4)
WRITES = (6, 16)
MAX_FRAME = 256


@dataclass(frozen=True)
class Frame:
    """A frame or rejected byte sequence, timestamped by the caller."""

    raw: bytes
    crc_ok: bool
    direction: str
    slave: int | None = None
    function: int | None = None
    start: int | None = None
    count: int | None = None
    words: tuple[int, ...] = ()
    issue: str | None = None
    exception: int | None = None


def word(data: bytes, offset: int) -> int:
    """Read one wire-order register."""
    return int.from_bytes(data[offset:offset + 2], "big")


def words(data: bytes) -> tuple[int, ...]:
    """Read a sequence of wire-order registers."""
    return tuple(word(data, offset) for offset in range(0, len(data), 2))


def shapes(data: bytes) -> list[tuple[int, str]]:
    """Return plausible lengths and roles given the bytes available."""
    if len(data) < 2 or data[0] > 247:
        return []
    fn = data[1]
    if 129 <= fn <= 255:
        return [(5, "exception")]
    if fn in READS:
        result = [(8, "request")]
        if len(data) >= 3 and 2 <= data[2] <= 250 and not data[2] % 2:
            result.append((5 + data[2], "response"))
        return result
    if fn == 6:
        return [(8, "echo")]
    if fn == 16:
        result = [(8, "response")]
        if len(data) >= 7 and 2 <= data[6] <= 246 and data[6] == 2 * word(data, 4):
            result.append((9 + data[6], "request"))
        return result
    return []


def plausible(raw: bytes, role: str) -> bool:
    """Validate semantics that can be checked without knowing direction."""
    fn = raw[1]
    if raw[0] == 0 and not (fn in WRITES and role in ("request", "echo")):
        return False
    if (fn in READS and role == "request") or fn == 16:
        start, count = word(raw, 2), word(raw, 4)
        return 1 <= count <= (123 if fn == 16 else 125) and start + count <= 65536
    return True


class RTUParser:
    """Use CRC and function structure first, with optional receive-gap hints."""

    def __init__(self, response_timeout: float = 1.0, gap: float = 0.1) -> None:
        self.buffer = b""
        self.last_byte: float | None = None
        self.pending: tuple[Frame, float] | None = None
        self.response_timeout = response_timeout
        self.gap = gap
        self.timeouts: list[int] = []

    def feed(self, chunk: bytes, now: float) -> list[Frame]:
        """Accept an arbitrary chunk, preserving incomplete candidates."""
        result = self.idle(now)
        if chunk:
            self.buffer += chunk
            self.last_byte = now
            result.extend(self._drain(now, final=False))
        return result

    def idle(self, now: float, *, force: bool = False) -> list[Frame]:
        """Resolve buffered bytes at a host receive gap and expire requests."""
        result = []
        if self.buffer and self.last_byte is not None and (force or now - self.last_byte >= self.gap):
            result = self._drain(self.last_byte, final=True, retain_partial=not force and now - self.last_byte < 2)
        if self.pending and (force or now - self.pending[1] >= self.response_timeout):
            self._expire()
        return result

    def _expire(self) -> None:
        if self.pending:
            slave = self.pending[0].slave
            if slave:
                self.timeouts.append(slave)
            self.pending = None

    def _matches(self, raw: bytes, role: str) -> bool:
        if not self.pending:
            return False
        request = self.pending[0]
        if (raw[0], raw[1] & 127) != (request.slave, request.function):
            return False
        if role == "exception":
            return True
        if role == "echo":
            return raw == request.raw
        if role != "response":
            return False
        if raw[1] in READS:
            return raw[2] == 2 * request.count
        return raw[2:6] == request.raw[2:6]

    def _candidate(self, data: bytes, final: bool) -> tuple[bytes, str] | None:
        lengths = shapes(data)
        candidates = [
            (data[:size], role) for size, role in lengths
            if size <= len(data) and plausible(data[:size], role) and valid_crc(data[:size])
        ]
        for raw, role in candidates:
            if self._matches(raw, role):
                return raw, role
        if candidates:
            raw, role = max(candidates, key=lambda candidate: len(candidate[0]))
            # Avoid using an overlapping request prefix if a matched read reply is still arriving.
            if not final and self.pending and role == "request" and raw[1] in READS:
                request = self.pending[0]
                if (raw[0], raw[1], raw[2]) == (request.slave, request.function, 2 * request.count):
                    if len(data) < 5 + raw[2]:
                        return None
            return raw, role
        if final and len(data) >= 4 and data[0] <= 247 and 0 < data[1] < 128 and data[1] not in READS + WRITES:
            # Unknown functions have no known shape. A gap or a CRC prefix supplies a boundary.
            crc = 0xFFFF
            end = 0
            for index, value in enumerate(data[:MAX_FRAME], 1):
                crc = update_crc(crc, value)
                if index >= 4 and crc == 0:
                    end = index
            if end:
                return data[:end], "unknown"
        return None

    def _drain(self, now: float, final: bool, retain_partial: bool = False) -> list[Frame]:
        result = []
        offset = 0
        data = self.buffer
        while offset < len(data):
            tail = data[offset:]
            candidate = self._candidate(tail, final)
            if candidate:
                raw, role = candidate
                result.append(self._decode(raw, role, now))
                offset += len(raw)
                continue
            if not final and len(tail) <= MAX_FRAME:
                break
            limit = min(len(tail), MAX_FRAME)
            skip = next(
                (i for i in range(1, limit) if self._candidate(tail[i:], final)),
                limit,
            )
            if (retain_partial and skip == len(tail) and len(tail) < MAX_FRAME
                    and (len(tail) < 3 or any(size > len(tail) for size, _role in shapes(tail)))):
                break
            rejected = tail[:skip]
            complete = any(size == skip for size, _role in shapes(rejected))
            crc_ok = valid_crc(rejected)
            issue = "malformed" if crc_ok else "crc_error" if complete else "incomplete_or_unframed"
            result.append(Frame(rejected, crc_ok, "unknown", rejected[0],
                                rejected[1] if skip >= 2 else None, issue=issue))
            offset += skip
        self.buffer = data[offset:]
        return result

    def _decode(self, raw: bytes, role: str, now: float) -> Frame:
        slave, fn = raw[0], raw[1] & 127
        if self._matches(raw, role):
            request = self.pending[0]
            self.pending = None
            payload = words(raw[3:-2]) if fn in READS and role != "exception" else request.words
            return Frame(raw, True, "slave_to_master", slave, fn, request.start,
                         request.count, () if role == "exception" else payload,
                         "exception" if role == "exception" else None,
                         raw[2] if role == "exception" else None)
        if role in ("request", "echo"):
            start = word(raw, 2)
            count = 1 if fn == 6 else word(raw, 4)
            payload = (word(raw, 4),) if fn == 6 else words(raw[7:-2]) if fn == 16 else ()
            frame = Frame(raw, True, "ambiguous_echo" if role == "echo" and slave else
                          "master_to_slave", slave, fn, start, count, payload)
            self._expire()
            if slave:
                self.pending = frame, now
            return frame
        if role == "response":
            if self.pending and self.pending[0].slave == slave:
                self._expire()
            if fn == 16:
                return Frame(raw, True, "slave_to_master", slave, fn, word(raw, 2),
                             word(raw, 4), issue="unmatched_response")
            return Frame(raw, True, "slave_to_master", slave, fn, count=raw[2] // 2,
                         words=words(raw[3:-2]), issue="unmatched_response")
        if role == "exception":
            return Frame(raw, True, "slave_to_master", slave, fn,
                         issue="unmatched_exception", exception=raw[2])
        return Frame(raw, True, "unknown", slave, fn, issue="unsupported_function")

