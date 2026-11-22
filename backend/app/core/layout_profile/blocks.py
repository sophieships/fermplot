"""Tables stacked in one file: the blocks a layout profile reads, and those it leaves unread."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Annotated, Protocol, Self

from pydantic import Field, field_validator, model_validator

from app.core.layout_profile.grammar_model import GrammarModel

MARKER_CHARS = 100
MAX_BLOCKS = 1_024

Marker = Annotated[str, Field(min_length=1, max_length=MARKER_CHARS)]


class _Kinded(Protocol):
    @property
    def kind(self) -> str: ...


class _Selected(Protocol):
    @property
    def select(self) -> str: ...


class _Roled(Protocol):
    @property
    def role(self) -> str: ...


class _FittedProfile(Protocol):
    """The fields of a layout profile that its blocks must fit."""

    @property
    def container(self) -> _Kinded: ...
    @property
    def target(self) -> str: ...
    @property
    def unread_rows(self) -> object | None: ...
    @property
    def series(self) -> _Selected | None: ...
    @property
    def columns(self) -> Sequence[_Roled]: ...
    @property
    def shape(self) -> str: ...
    def positions(self, role: str) -> list[int]: ...
    def labels(self) -> dict[int, str]: ...


def _padded(texts: Iterable[str]) -> list[str]:
    return sorted(text for text in texts if text != text.strip())


def _repeated(texts: Iterable[str]) -> list[str]:
    return sorted(text for text, count in Counter(texts).items() if count > 1)


class ReadBlock(GrammarModel):
    """A block read as one series: the marker line that starts it, and the header it holds.

    ``series``, a part of ``marker``, names the series; without it the marker does. A block
    without ``header`` holds the profile's ``header.find``.
    """

    marker: Marker
    series: str | None = Field(default=None, min_length=1)
    header: tuple[str, ...] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _named(self) -> Self:
        padded = _padded((self.marker, self.series or "", *(self.header or ())))
        if padded:
            raise ValueError(f"{padded} have surrounding whitespace")
        if self.series is not None and self.series not in self.marker:
            raise ValueError(f"the series {self.series!r} is not part of the marker")
        return self

    @property
    def label(self) -> str:
        """Return the series the block names."""
        return self.marker if self.series is None else self.series


class Blocks(GrammarModel):
    """Tables stacked in one file, each from a marker line to an empty line or the next marker.

    ``read`` lists the blocks read, one series each, and ``unread`` the markers of the
    blocks counted and never read. Both are stored sorted by marker.
    """

    read: tuple[ReadBlock, ...] = Field(min_length=1, max_length=MAX_BLOCKS)
    unread: tuple[Marker, ...] = Field(default=(), max_length=MAX_BLOCKS)

    @field_validator("read")
    @classmethod
    def _sorted_read(cls, read: tuple[ReadBlock, ...]) -> tuple[ReadBlock, ...]:
        return tuple(sorted(read, key=lambda block: block.marker))

    @field_validator("unread")
    @classmethod
    def _sorted_unread(cls, unread: tuple[str, ...]) -> tuple[str, ...]:
        padded = _padded(unread)
        if padded:
            raise ValueError(f"unread markers {padded} have surrounding whitespace")
        return tuple(sorted(unread))

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        markers = _repeated((*(block.marker for block in self.read), *self.unread))
        if markers:
            raise ValueError(f"markers {markers} are declared more than once")
        series = _repeated(block.label for block in self.read)
        if series:
            raise ValueError(f"read blocks name the series {series} more than once")
        return self

    def markers(self) -> frozenset[str]:
        """Return every declared marker, read or unread."""
        return frozenset((*(block.marker for block in self.read), *self.unread))

    def chosen(self, select: str | None) -> ReadBlock:
        """Return the block a reading reads: the selected series', else the first by marker."""
        if select is None:
            return self.read[0]
        return next(block for block in self.read if block.label == select)

    def fit(self, profile: _FittedProfile) -> None:
        """Refuse a profile whose other fields the blocks do not fit.

        Raises:
            ValueError: Naming the field, or the read block, that does not fit.
        """
        if profile.container.kind != "delimited" or profile.target != "timeseries":
            raise ValueError("blocks are read only from a delimited file for a timeseries target")
        if profile.positions("series_key") or profile.labels():
            raise ValueError("blocks name the series, so no column has a series_key or label")
        if profile.unread_rows is not None:
            raise ValueError("a profile with blocks has no unread_rows")
        if profile.series is not None and profile.series.select not in self._labels():
            raise ValueError(f"series selects {profile.series.select!r}, which no block names")
        columns, values = profile.columns, profile.positions("value")
        for block in self.read:
            header = block.header
            if header is None:
                continue
            if len(header) != len(columns):
                raise ValueError(
                    f"read block {block.marker!r} holds {len(header)} header cells for "
                    f"{len(columns)} columns"
                )
            blank = [i for i, cell in enumerate(header) if not cell and columns[i].role != "unread"]
            if blank:
                raise ValueError(f"read block {block.marker!r} has blank header cells {blank}")
            repeated = _repeated(header[i] for i in values) if profile.shape == "wide" else []
            if repeated:
                raise ValueError(f"read block {block.marker!r} repeats value headers {repeated}")

    def _labels(self) -> set[str]:
        return {block.label for block in self.read}
