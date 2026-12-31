"""Batch delivery of parsed records to a preview while keeping ingestion in file order."""

from typing import Protocol

from app.core.record_producers import RawRecord


class RecordBatch(Protocol):
    """Collect preview evidence before the executor discards each batch."""

    counts: dict[str, int]
    omission_offset: int

    def add(self, records: list[RawRecord], header_row: int) -> None: ...
    def retained(self) -> list[RawRecord]: ...


class RecordBuffer:
    def __init__(self, header_row: int) -> None:
        self.header_row = header_row
        self.records: list[RawRecord] = []
        self.count = 0
        self.batch: RecordBatch | None = None
        self.counts: dict[str, int] | None = None

    def append(self, record: RawRecord) -> None:
        self.records.append(record)
        self.count += 1
        if self.batch and len(self.records) >= 4096:
            self.batch.add(self.records, self.header_row)
            self.records.clear()

    def finish(self) -> None:
        if self.batch:
            self.batch.add(self.records, self.header_row)
            self.records = self.batch.retained()
            self.counts = self.batch.counts
