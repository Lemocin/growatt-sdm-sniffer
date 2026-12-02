"""Register inventory independent of Home Assistant and the capture transport."""

from datetime import datetime

from .modbus_parser import Frame, READS, WRITES
from .register_definitions import interpretations, reference


def register_key(slave: int, table: int, offset: int) -> str:
    """Identify a word independently of the function used to access it."""
    return f"{slave}:{table}:{offset}"


class Observations:
    """Count queries and preserve the latest data and 16 changes per word."""

    def __init__(self, byte_order: str, word_order: str, records: dict | None = None) -> None:
        self.byte_order = byte_order
        self.word_order = word_order
        self.records = records if records is not None else {}

    def interpret(self, raw: tuple[int, ...]) -> dict:
        """Apply the configured byte and word ordering."""
        return interpretations(raw, self.byte_order, self.word_order)

    def record(self, frame: Frame, stamp: str) -> set[str]:
        """Record observed requests or data confirmed by a matching reply."""
        if frame.issue or frame.start is None or frame.count is None:
            return set()
        table = 4 if frame.function == 4 else 3
        request = frame.direction in ("master_to_slave", "ambiguous_echo")
        if frame.function not in READS + WRITES or frame.slave == 0:
            return set()
        changed = set()
        for index in range(frame.count if request else len(frame.words)):
            offset = frame.start + index
            key = register_key(frame.slave, table, offset)
            entry = self.records.setdefault(key, {
                "slave": frame.slave, "table": "input" if table == 4 else "holding",
                "offset": offset, "reference": reference(table, offset),
                "queries": 0, "responses": 0, "history": [],
            })
            if request:
                entry["queries"] += 1
                entry.setdefault("first_query", stamp)
                entry["last_query"] = stamp
                continue
            raw = list(frame.words[index:index + 2])
            entry["responses"] += 1
            entry["last_response"] = stamp
            if entry.get("raw") != raw or entry.get("function") != frame.function:
                entry["history"].append({"timestamp": stamp, "raw": raw, "function": frame.function})
                del entry["history"][:-16]
            entry.update(raw=raw, function=frame.function)
            changed.add(key)
        return changed

    def details(self, entry: dict) -> dict:
        """Export raw and interpreted data using the current decoding settings."""
        details = entry.copy()
        first = entry.get("first_query")
        if first and entry["queries"] > 1:
            elapsed = (datetime.fromisoformat(entry["last_query"]) - datetime.fromisoformat(first)).total_seconds()
            if elapsed > 0:
                details["average_queries_per_second"] = round((entry["queries"] - 1) / elapsed, 4)
        if "raw" in entry:
            details.update(hex=f"0x{entry['raw'][0]:04X}",
                           interpretations=self.interpret(tuple(entry["raw"])))
        return details

