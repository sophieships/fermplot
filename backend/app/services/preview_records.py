from concurrent.futures import CancelledError
from threading import Event

from app.core.layout_profile import LayoutProfile, LayoutRefusal
from app.core.profiled_table import unstorable
from app.core.record_producers import RawRecord


class PreviewRecords:
    """Keep only the displayed cells and the endpoints needed to compute elapsed time."""

    def __init__(self, profile: LayoutProfile, stop: Event | None, omission_offset: int) -> None:
        self.stop = stop
        self.omission_offset = omission_offset
        self.profile = profile
        self.counts: dict[str, int] = {}
        self.units: dict[str, tuple[int, str | None]] = {}
        self.refusal: LayoutRefusal | None = None
        self.sample: list[RawRecord] = []
        self.sample_rows: set[int] = set()
        self.first: dict[tuple[str, bool], RawRecord] = {}
        self.last: dict[tuple[str, bool], RawRecord] = {}
        self.final: dict[str, RawRecord] = {}

    def add(self, records: list[RawRecord], header_row: int) -> None:
        if self.stop is not None and self.stop.is_set():
            raise CancelledError
        if self.profile.target != "samples" and self.refusal is None:
            self.refusal = unstorable(self.profile, records, header_row, self.units)
        for record in records:
            name = record["column_name"]
            self.counts[name] = self.counts.get(name, 0) + 1
            index = record["row_index"]
            if len(self.sample_rows) < 3 or index in self.sample_rows:
                self.sample_rows.add(index)
                self.sample.append(record)
            instant = record["ts_utc"]
            key = name, instant is not None
            first = self.first.setdefault(key, record)
            last = self.last.setdefault(key, record)
            if instant is None:
                earlier = record["time_hours"] < first["time_hours"]
                later = record["time_hours"] >= last["time_hours"]
            else:
                earlier = first["ts_utc"] is not None and instant < first["ts_utc"]
                later = last["ts_utc"] is not None and instant >= last["ts_utc"]
            if earlier:
                self.first[key] = record
            if later:
                self.last[key] = record
            self.final[name] = record

    def retained(self) -> list[RawRecord]:
        if self.refusal is not None:
            raise self.refusal
        kept = [*self.sample, *self.first.values(), *self.last.values(), *self.final.values()]
        return sorted(
            {id(r): r for r in kept}.values(), key=lambda r: (r["row_index"], r["column_position"])
        )
