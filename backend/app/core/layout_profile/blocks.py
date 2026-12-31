"""Tables stacked in one file: the blocks a layout profile reads, and those it leaves unread."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from app.core.layout_profile.grammar_model import GrammarModel

MARKER_CHARS = 100
MAX_BLOCKS = 1_024

Marker = Annotated[str, Field(min_length=1, max_length=MARKER_CHARS)]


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

    source: Literal["headers", "sheets"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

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
        if self.source and (self.unread or any(b.series or b.header for b in self.read)):
            raise ValueError("repeated tables use one header and one marker per series")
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
