"""Lazy reading of length-bounded UTF-8 lines from an ambr250 member."""

from __future__ import annotations

import codecs
from collections.abc import Callable, Iterator

from app.core.ambr.refusal import AmbrRefusal

MAX_LINE_BYTES = 4096


def bounded_lines(
    data: bytes,
    too_long: Callable[[int, int], AmbrRefusal],
    not_utf8: Callable[[int], AmbrRefusal],
) -> Iterator[str]:
    """Yield each line of ``data`` without its LF or CRLF terminator, decoding one at a time.

    A leading UTF-8 BOM is skipped, and a final terminator does not start an empty line.

    Raises:
        AmbrRefusal: ``too_long(line_number, MAX_LINE_BYTES)`` for a longer line, and
            ``not_utf8(byte_offset)`` for a line that is not UTF-8.
    """
    limit = MAX_LINE_BYTES
    position = len(codecs.BOM_UTF8) if data.startswith(codecs.BOM_UTF8) else 0
    number = 0
    while position < len(data):
        newline = data.find(b"\n", position)
        stop = len(data) if newline == -1 else newline
        number += 1
        if stop - position > limit + 1:
            raise too_long(number, limit)
        raw = data[position:stop].removesuffix(b"\r")
        if len(raw) > limit:
            raise too_long(number, limit)
        try:
            line = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise not_utf8(position + exc.start) from exc
        yield line
        position = stop + 1
