"""Replay validated delimited cells without keeping a Python object for every cell."""

from array import array
from collections.abc import Iterator
from concurrent.futures import CancelledError
from io import BytesIO
from threading import Event

from app.core.layout_profile.cells import is_missing
from app.core.layout_profile.refusal import LAYOUT_NOT_TABULAR, LayoutRefusal

_NO_MARKERS: frozenset[str] = frozenset()


def too_many_labels() -> LayoutRefusal:
    return LayoutRefusal(
        LAYOUT_NOT_TABULAR,
        "Too many labels to review safely. Split the file by vessel or time and upload again.",
        {"reason": "too_many_labels"},
    )


class PackedColumn:
    """One newline-delimited stream. The tokenizer rejects cells spanning lines."""

    def __init__(self, stop: Event | None) -> None:
        self.stop = stop
        self.data = BytesIO()
        self.count = 0

    def append(self, text: str) -> None:
        self.data.write(text.encode())
        self.data.write(b"\n")
        self.count += not is_missing(text, _NO_MARKERS)

    def texts(self) -> Iterator[str]:
        self.data.seek(0)
        for line in self.data:
            if self.stop and self.stop.is_set():
                raise CancelledError
            yield line[:-1].decode()


class Filled:
    def __init__(self, indices: array[int], column: PackedColumn) -> None:
        self.indices = indices
        self.column = column

    def __len__(self) -> int:
        """Return the number of non-missing cells."""
        return self.column.count

    def __iter__(self) -> Iterator[tuple[int, str]]:
        """Yield trimmed cells with their original row numbers."""
        for i, text in zip(self.indices, self.column.texts(), strict=True):
            if not is_missing(text, _NO_MARKERS):
                yield i, text.strip()


class PackedRows:
    def __init__(self, width: int, stop: Event | None) -> None:
        self.indices: array[int] = array("I")
        self.columns = [PackedColumn(stop) for _ in range(width)]

    def append(self, index: int, cells: list[str]) -> None:
        self.indices.append(index)
        for column, text in zip(self.columns, cells, strict=True):
            column.append(text)

    def __iter__(self) -> Iterator[tuple[int, list[str]]]:
        """Reassemble one physical row at a time."""
        rows = zip(*(column.texts() for column in self.columns), strict=True)
        for i, cells in zip(self.indices, rows, strict=True):
            yield i, list(cells)
