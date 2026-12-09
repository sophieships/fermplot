"""Open bounded workbook parts and parse their XML without DTDs."""

from __future__ import annotations

import io
import lzma
import posixpath
import struct
import zipfile
import zlib
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from xml.parsers import expat

from skeleton_reading import SkeletonRefused

MIB = 1024 * 1024
MAX_BYTES = 50 * MIB
MAX_MEMBER_BYTES = 96 * MIB
LIMITS = {
    "directory_bytes": MIB,
    "members": 1_024,
    "member_bytes": MAX_MEMBER_BYTES,
    "read_bytes": 128 * MIB,
    # The byte cap bounds the ratio of any member with a nonempty compressed stream.
    "compression_ratio": MAX_MEMBER_BYTES,
    "depth": 256,
    "sheets": 1_024,
    "relationships": 4_096,
    "styles": 65_536,
    "number_formats": 65_536,
    "format_chars": 4 * MIB,
    "shared_strings": 4_000_000,
    "columns": 4_096,
    "rows": 1_048_576,
    "cells": 4_000_000,
    "cell_elements": 4_000_000,
    "merges": 10_000,
    "column_spans": 16_384,
    "shared_text": 64 * MIB,
}
MAX_COLUMNS = LIMITS["columns"]
XML_TRUE = {"1", "true"}
WORKBOOK = "xl/workbook.xml"
RELATIONSHIPS = "xl/_rels/workbook.xml.rels"
PACKAGE_PARTS = ("[Content_Types].xml", "_rels/.rels")
END_RECORD = struct.Struct("<4s4H2LH")
END_SIGNATURE = b"PK\x05\x06"
ZIP_ERRORS = (
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    EOFError,
    OSError,
    RuntimeError,
)
XML_ERRORS = (*ZIP_ERRORS, expat.ExpatError, LookupError, ValueError)


def check_bound(bound: str, found: int) -> None:
    """Refuse a workbook exceeding its named limit."""
    limit = LIMITS[bound]
    if found > limit:
        raise SkeletonRefused(f"workbook {bound} bound exceeded ({found} > {limit})")


def _check_directory(data: bytes) -> None:
    tail = len(data) - END_RECORD.size
    end = tail
    if not (data.startswith(END_SIGNATURE, tail) and data.endswith(b"\0\0")):
        end = data.rfind(END_SIGNATURE, max(0, tail - 65_535))
    if not 0 <= end <= tail:
        raise SkeletonRefused("the workbook ZIP has no central directory end record")
    if end >= 20 and data.startswith(b"PK\x06\x07", end - 20):
        raise SkeletonRefused("the workbook ZIP64 directory exceeds the supported ZIP bounds")
    check_bound("directory_bytes", END_RECORD.unpack_from(data, end)[5])


class Archive:
    """The XML parts of one ZIP archive."""

    def __init__(self, archive: zipfile.ZipFile) -> None:
        self.zip = archive
        infos = archive.infolist()
        check_bound("members", len(infos))
        self.members: dict[str, list[zipfile.ZipInfo]] = {}
        for info in infos:
            self.members.setdefault(info.filename.casefold(), []).append(info)

    def has(self, name: str) -> bool:
        """Tell whether the part occurs in the directory."""
        return name.casefold() in self.members

    def _info(self, name: str) -> zipfile.ZipInfo:
        infos = self.members.get(name.casefold(), [])
        if len(infos) != 1:
            raise SkeletonRefused(f"the workbook has {len(infos)} parts named {name!r}")
        info = infos[0]
        if info.flag_bits & 1:
            raise SkeletonRefused(f"the workbook part {name!r} is encrypted")
        return info

    def check_parts(self, names: list[str]) -> None:
        """Bound the inflated sizes of the parts needed to read a sheet."""
        total = 0
        for name in dict.fromkeys(part.casefold() for part in names):
            info = self._info(name)
            check_bound("member_bytes", info.file_size)
            limit = LIMITS["compression_ratio"]
            if info.file_size > limit * info.compress_size:
                raise SkeletonRefused(f"workbook compression_ratio bound exceeded in {name!r}")
            total += info.file_size
        check_bound("read_bytes", total)

    def parse(
        self,
        name: str,
        start: Callable[[list[str], dict[str, str]], None] | None = None,
        end: Callable[[list[str]], None] | None = None,
        text: Callable[[list[str], str], None] | None = None,
    ) -> None:
        """Parse one part with optional element and character handlers."""
        path: list[str] = []
        parser = expat.ParserCreate(namespace_separator=" ")
        parser.buffer_text = True

        def refuse(*_: object) -> None:
            raise SkeletonRefused(f"the workbook part {name!r} declares a DTD")

        def opened(tag: str, attrs: dict[str, str]) -> None:
            path.append(tag.rpartition(" ")[2])
            check_bound("depth", len(path))
            if start is not None:
                start(path, attrs)

        def closed(_: str) -> None:
            if end is not None:
                end(path)
            path.pop()

        parser.StartDoctypeDeclHandler = refuse
        parser.StartElementHandler = opened
        parser.EndElementHandler = closed
        if text is not None:
            parser.CharacterDataHandler = lambda data: text(path, data)
        try:
            with self.zip.open(self._info(name)) as stream:
                while chunk := stream.read(MIB):
                    parser.Parse(chunk, False)
                parser.Parse(b"", True)
        except XML_ERRORS as error:
            raise SkeletonRefused(f"the workbook part {name!r} cannot be read: {error}") from error


@contextmanager
def open_archive(data: bytes) -> Generator[Archive, None, None]:
    """Open a workbook after bounding its archive and central directory."""
    if len(data) > MAX_BYTES:
        raise SkeletonRefused(f"the workbook is {len(data)} bytes; at most {MAX_BYTES} are read")
    _check_directory(data)
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except ZIP_ERRORS as error:
        raise SkeletonRefused(f"the workbook ZIP cannot be read: {error}") from error
    with archive:
        yield Archive(archive)


@dataclass(frozen=True)
class Relationship:
    """The last segment of a workbook relationship type and its local target."""

    kind: str
    target: str | None


@dataclass(frozen=True)
class SheetEntry:
    """A named sheet's visibility and relationship."""

    name: str
    hidden: bool
    part: Relationship


@dataclass(frozen=True)
class Book:
    """The workbook parts shared by all worksheets."""

    sheets: list[SheetEntry]
    date1904: bool
    styles: str | None
    strings: str | None
    parts: list[str]


def _target(target: str) -> str:
    if target.startswith("/") or target.startswith("xl/"):
        return posixpath.normpath(target.lstrip("/"))
    return posixpath.normpath(f"xl/{target}")


def read_book(archive: Archive) -> Book:
    """Read the sheet list, epoch, and relationships of a workbook."""
    parts = [name for name in PACKAGE_PARTS if archive.has(name)] + [WORKBOOK, RELATIONSHIPS]
    archive.check_parts(parts)
    relations: dict[str, Relationship] = {}
    sheets: list[SheetEntry] = []
    date1904 = False

    def relationship(path: list[str], attrs: dict[str, str]) -> None:
        if path[-1] == "Relationship":
            target = attrs.get("Target", "")
            relations[attrs.get("Id", "")] = Relationship(
                attrs.get("Type", "").rpartition("/")[2],
                _target(target) if target and attrs.get("TargetMode") != "External" else None,
            )
            check_bound("relationships", len(relations))

    def entry(path: list[str], attrs: dict[str, str]) -> None:
        nonlocal date1904
        if path[-1] == "sheet":
            rid = next((value for key, value in attrs.items() if key.endswith(" id")), "")
            part = relations.get(rid, Relationship("", None))
            hidden = attrs.get("state", "visible") != "visible"
            sheets.append(SheetEntry(attrs.get("name", ""), hidden, part))
            check_bound("sheets", len(sheets))
        elif path[-1] == "workbookPr" and "date1904" in attrs:
            date1904 = attrs["date1904"] in XML_TRUE

    def related(kind: str, default: str) -> str | None:
        target = next(
            (part.target for part in relations.values() if part.kind == kind and part.target), None
        )
        return target or (default if archive.has(default) else None)

    for name in parts[:-2]:
        archive.parse(name)
    archive.parse(RELATIONSHIPS, relationship)
    archive.parse(WORKBOOK, entry)
    return Book(
        sheets,
        date1904,
        related("styles", "xl/styles.xml"),
        related("sharedStrings", "xl/sharedStrings.xml"),
        parts,
    )
