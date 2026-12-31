"""The xlsx parts a sheet is read from, bounded before calamine reads any of them.

Every part calamine reads is first read here, counted against the bounds and parsed with a
DTD refused, then copied into an archive that is all calamine ever sees.
"""

from __future__ import annotations

import io
import lzma
import re
import struct
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from xml.parsers import expat

from app.core.layout_profile.refusal import LAYOUT_SHEET_NOT_FOUND, LayoutRefusal, echo
from app.core.layout_profile.xlsx_bounds import Tally, check, integer, invalid
from app.core.layout_profile.xlsx_sheet import (
    KIND_RANK,
    XML_TRUE,
    Handlers,
    SheetFacts,
    SheetScan,
    Style,
    local_name,
    style_reads,
)

REPORTED_SHEET_LIMIT = 20
SheetKind = Literal["worksheet", "chart", "other"]
_CHUNK = 1024 * 1024
CONTENT_TYPES = "[Content_Types].xml"
PACKAGE_RELS = "_rels/.rels"
WORKBOOK = "xl/workbook.xml"
WORKBOOK_RELS = "xl/_rels/workbook.xml.rels"
STYLES = "xl/styles.xml"
SHARED_STRINGS = "xl/sharedStrings.xml"
_BUILTIN_CODES = {
    9: "0%",
    10: "0.00%",
    14: "mm-dd-yy",
    15: "d-mmm-yy",
    16: "d-mmm",
    17: "mmm-yy",
    18: "h:mm AM/PM",
    19: "h:mm:ss AM/PM",
    20: "h:mm",
    21: "h:mm:ss",
    22: "m/d/yy h:mm",
    45: "mm:ss",
    46: "[h]:mm:ss",
    47: "mmss.0",
}
_BUILTIN_DATES = frozenset((*range(14, 23), *range(27, 37), 45, 47, *range(50, 59)))
_FORMAT_LITERAL = re.compile(r'"[^"]*"|\\.|\[[^\][]*\]|_.|\*.')
_THOUSANDS_SCALE = re.compile(r"[0#?],+(?![0#?,])")
_END = struct.Struct("<4s4H2LH")
_END_SIGNATURE = b"PK\x05\x06"
_ZIP64_LOCATOR = b"PK\x06\x07"
_MAX_COMMENT = 0xFFFF
_UNKNOWN_ENCODING = expat.errors.codes[expat.errors.XML_ERROR_UNKNOWN_ENCODING]
_ZIP_ERRORS = (
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    NotImplementedError,
    EOFError,
    OSError,
)

Found = Callable[[str, dict[str, str]], None]
Ended = Callable[[str], None]
Bind = Callable[[expat.XMLParserType], None]


def scales(code: str) -> bool:
    """Return whether a number format shows a value other than the stored one: ``%`` or ``,``."""
    bare = _FORMAT_LITERAL.sub("", code)
    return "%" in bare or _THOUSANDS_SCALE.search(bare) is not None


def percent_format(code: str) -> bool:
    """Only apply a scale common to all numeric sections of an Excel format."""
    bare = _FORMAT_LITERAL.sub("", code)
    return not _THOUSANDS_SCALE.search(bare) and all(
        section.count("%") == 1 for section in bare.split(";")[:3]
    )


def format_kind(code: str) -> str:
    """Return ``date``, ``duration`` or empty: what calamine converts a number in ``code`` to.

    This is calamine's ``detect_custom_number_format`` step for step, down to its bracket
    count wrapping at 256, so the scan checks every number calamine converts.
    """
    escaped = quoted = hms = ampm = False
    brackets = 0
    previous = " "
    for char in code:
        if escaped:
            escaped = False
        elif char in "_\\*":
            escaped = True
        elif quoted:
            quoted = char != '"'
        elif char == '"':
            quoted = True
        elif char == ";":
            return ""
        elif char == "[":
            brackets = (brackets + 1) % 256
        elif char == "]" and hms and brackets == 1:
            return "duration"
        elif char == "]":
            brackets = max(brackets - 1, 0)
        elif brackets == 0 and not ampm and char in "aA":
            ampm = True
        elif brackets == 0 and ampm and char in "pmPM/":
            return "date"
        elif brackets == 0 and not ampm and char in "dmhysDMHYS":
            return "date"
        elif not (hms and (char + previous).isascii() and char.lower() == previous.lower()):
            hms = previous == "[" and char in "mhsMHS"
        previous = char
    return ""


@dataclass(frozen=True)
class Parts:
    """What calamine cannot say about one bounded sheet.

    Attributes:
        sheet_hidden: Whether the workbook marks the sheet hidden or very hidden.
        date1904: Whether the workbook counts dates from 1904.
        facts: The sheet's cell facts.
    """

    sheet_hidden: bool
    date1904: bool
    facts: SheetFacts


def _directory_bytes(data: bytes) -> int:
    """Return the central directory size in the end record ``zipfile`` takes.

    The search is ``zipfile``'s own: the last 22 bytes when they hold a record with no
    comment, else the last record signature within a comment's reach of the end. A file
    with no record found here refuses, so no ZIP reader opens one the bound did not see.
    """
    tail = len(data) - _END.size
    if tail >= 0 and data.startswith(_END_SIGNATURE, tail) and data.endswith(b"\0\0"):
        end = tail
    else:
        end = data.rfind(_END_SIGNATURE, max(tail - _MAX_COMMENT, 0))
    if end < 0 or end > tail:
        raise invalid("zip", "The file is not a ZIP archive: it has no end record")
    if end >= 20 and data.startswith(_ZIP64_LOCATOR, end - 20):
        raise invalid("zip64", "The workbook is a ZIP64 archive, which no bounded workbook needs")
    return _END.unpack_from(data, end)[5]


def _elements(member: str, found: Found | None = None, ended: Ended | None = None) -> Handlers:
    depth = [0]

    def start(name: str, attrs: dict[str, str]) -> None:
        depth[0] += 1
        check("depth", depth[0], member=member)
        if found is not None:
            found(local_name(name), attrs)

    def end(name: str) -> None:
        depth[0] -= 1
        if ended is not None:
            ended(local_name(name))

    return {"StartElementHandler": start, "EndElementHandler": end}


class _Archive:
    def __init__(self, data: bytes) -> None:
        check("directory_bytes", _directory_bytes(data))
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
            infos = self.zip.infolist()
        except _ZIP_ERRORS as exc:
            raise invalid(
                "zip", f"The file is not a readable ZIP archive: {echo(str(exc))}"
            ) from exc
        check("members", len(infos))
        self.infos: dict[str, list[zipfile.ZipInfo]] = {}
        for info in infos:
            self.infos.setdefault(info.filename.casefold(), []).append(info)
        self.read_bytes = 0
        self.copied: set[str] = set()
        self.output = io.BytesIO()
        # Deflated, since calamine holds the whole archive in memory while it reads.
        self.copy = zipfile.ZipFile(self.output, "w", zipfile.ZIP_DEFLATED, compresslevel=1)

    def has(self, name: str) -> bool:
        return name.casefold() in self.infos

    def read(
        self, name: str, handlers: Handlers, bind: Bind | None = None, copy_as: str | None = None
    ) -> None:
        """Parse one part into ``handlers`` and copy it, as ``copy_as`` if given, or refuse it.

        Raises:
            LayoutRefusal: When the part is missing, ambiguous, encrypted, corrupt, past a
                bound, not well-formed XML, in an encoding that cannot be read, declares a
                DTD, or would be copied twice.
        """
        infos = self.infos.get(name.casefold(), [])
        copy_name = copy_as or name
        if copy_name.casefold() in self.copied:
            raise invalid(
                "member_duplicate", f"The workbook reads the part {copy_name!r} twice", member=name
            )
        self.copied.add(copy_name.casefold())
        if len(infos) != 1:
            failure = "member_missing" if not infos else "member_duplicate"
            raise invalid(
                failure, f"The workbook has {len(infos)} parts named {name!r}", member=name
            )
        info = infos[0]
        if info.flag_bits & 0x1:
            raise invalid("encrypted", f"The workbook part {name!r} is encrypted", member=name)
        check("read_bytes", self.read_bytes, member=name)
        parser = _parser(name, handlers)
        if bind is not None:
            bind(parser)
        size = 0
        try:
            with self.zip.open(info) as stream, self.copy.open(copy_name, "w") as copy:
                while chunk := stream.read(_CHUNK):
                    size += len(chunk)
                    self.read_bytes += len(chunk)
                    check("member_bytes", size, member=name)
                    check("read_bytes", self.read_bytes, member=name)
                    parser.Parse(chunk, False)
                    copy.write(chunk)
                parser.Parse(b"", True)
        except _ZIP_ERRORS as exc:
            raise invalid(
                "zip", f"The workbook part {name!r} cannot be read: {echo(str(exc))}", member=name
            ) from exc
        except expat.ExpatError as exc:
            raise invalid(
                "xml",
                f"The workbook part {name!r} is not well-formed XML: {echo(str(exc))}",
                member=name,
                line=exc.lineno,
            ) from exc
        except (LookupError, ValueError) as exc:
            if parser.ErrorCode != _UNKNOWN_ENCODING:
                raise
            raise invalid(
                "xml",
                f"The workbook part {name!r} declares an encoding that cannot be read: "
                f"{echo(str(exc))}",
                member=name,
            ) from exc

    def archive(self) -> bytes:
        self.copy.close()
        return self.output.getvalue()


def _parser(name: str, handlers: Handlers) -> expat.XMLParserType:
    def refuse(*_: object) -> None:
        raise invalid("dtd", f"The workbook part {name!r} declares a DTD or an entity", member=name)

    parser = expat.ParserCreate(namespace_separator=" ")
    settings = {
        "StartDoctypeDeclHandler": refuse,
        "EntityDeclHandler": refuse,
        "buffer_text": True,
        **handlers,
    }
    for attribute, value in settings.items():
        setattr(parser, attribute, value)
    return parser


def _member(target: str) -> str:
    if target.startswith("/"):
        return target[1:]
    return target if target.startswith("xl/") else f"xl/{target}"


@dataclass(frozen=True)
class SheetEntry:
    """One sheet the workbook lists: its name, what its part holds and whether it is hidden.

    Attributes:
        name: The sheet's name.
        kind: ``worksheet``, ``chart`` or ``other``, from the part its relationship names.
        hidden: Whether the workbook marks it hidden or very hidden.
    """

    name: str
    kind: SheetKind
    hidden: bool


@dataclass(frozen=True)
class _Book:
    sheets: list[tuple[str, str | None, str]]
    relations: dict[str, tuple[str, str, str | None]]
    date1904: bool

    def relation(self, rid: str | None) -> tuple[str, str, str | None]:
        return self.relations.get(rid or "", ("", "", None))


def _book(archive: _Archive) -> _Book:
    sheets: list[tuple[str, str | None, str]] = []
    epoch = {"date1904": False}
    book_tally = Tally(member=WORKBOOK)

    def book(local: str, attrs: dict[str, str]) -> None:
        if local == "sheet":
            book_tally.add("sheets")
            rid = next((v for k, v in attrs.items() if k.endswith(" id")), None)
            sheets.append((attrs.get("name", ""), rid, attrs.get("state", "visible")))
        elif local == "definedName":
            book_tally.add("defined_names")
        elif local == "workbookPr" and "date1904" in attrs:
            epoch["date1904"] = attrs["date1904"] in XML_TRUE

    relations: dict[str, tuple[str, str, str | None]] = {}
    rels_tally = Tally(member=WORKBOOK_RELS)

    def rels(local: str, attrs: dict[str, str]) -> None:
        if local == "Relationship":
            rels_tally.add("relationships")
            relations[attrs.get("Id", "")] = (
                attrs.get("Type", ""),
                attrs.get("Target", ""),
                attrs.get("TargetMode"),
            )

    archive.read(WORKBOOK, _elements(WORKBOOK, book))
    archive.read(WORKBOOK_RELS, _elements(WORKBOOK_RELS, rels))
    return _Book(sheets, relations, epoch["date1904"])


def _kind(relation: str) -> SheetKind:
    part = relation.rpartition("/")[2]
    if part == "worksheet":
        return "worksheet"
    return "chart" if part == "chartsheet" else "other"


def _sheet_member(book: _Book, sheet: str) -> tuple[str, bool, str | None]:
    match = next((entry for entry in book.sheets if entry[0] == sheet), None)
    if match is None:
        names = [echo(entry[0]) for entry in book.sheets[:REPORTED_SHEET_LIMIT]]
        raise LayoutRefusal(
            LAYOUT_SHEET_NOT_FOUND,
            f"The workbook has no sheet named {sheet!r}",
            {"sheet": sheet, "sheets": names, "sheet_count": len(book.sheets)},
        )
    kind, target, mode = book.relation(match[1])
    if not target or mode == "External":
        raise invalid("sheet_part", f"Sheet {sheet!r} names no part of the workbook", sheet=sheet)
    if not kind.endswith("/worksheet"):
        raise LayoutRefusal(
            LAYOUT_SHEET_NOT_FOUND,
            f"Sheet {sheet!r} is a {kind.rpartition('/')[2] or 'part'}, not a worksheet of cells",
            {"sheet": sheet, "kind": echo(kind.rpartition("/")[2])},
        )
    styles = next(
        (
            t
            for k, t, m in book.relations.values()
            if k.endswith("/styles") and t and m != "External"
        ),
        None,
    )
    hidden = match[2] != "visible"
    return _member(target), hidden, styles and _member(styles)


def _styles(archive: _Archive, member: str | None) -> list[Style]:
    """Return each cell style's number format, read where calamine reads them.

    Calamine reads ``numFmt`` inside ``numFmts`` and ``xf`` inside ``cellXfs``, each until
    the first end of its kind. It finds a format by the id's raw text, so a style's kind
    is the stricter of its custom and its built-in format's, and reads a format once for
    each style that uses it, which ``format_chars`` bounds.
    """
    name = member or STYLES
    custom: dict[int, str] = {}
    numbers: list[int] = []
    inside = [""]
    tally = Tally(member=name)

    def found(local: str, attrs: dict[str, str]) -> None:
        if not inside[0] and local in ("numFmts", "cellXfs"):
            inside[0] = local
        elif local == "numFmt" and inside[0] == "numFmts":
            tally.add("number_formats")
            number = integer(attrs.get("numFmtId", ""), "a number format id", member=name)
            if number in custom:
                raise invalid("structure", f"Two number formats share id {number}", member=name)
            if "formatCode" in attrs:
                custom[number] = attrs["formatCode"]
        elif local == "xf" and inside[0] == "cellXfs":
            tally.add("styles")
            numbers.append(integer(attrs.get("numFmtId", "0"), "a number format id", member=name))

    def ended(local: str) -> None:
        if local == inside[0]:
            inside[0] = ""

    if member is not None or archive.has(STYLES):
        archive.read(name, _elements(name, found, ended), copy_as=STYLES)
    tally.add("format_chars", sum(len(custom.get(number, "")) for number in numbers))
    formats = {number: _style(number, custom.get(number)) for number in set(numbers)}
    return [formats[number] for number in numbers]


def _style(number: int, custom: str | None) -> Style:
    builtin = "date" if number in _BUILTIN_DATES else "duration" if number == 46 else ""
    if custom is None:
        code = _BUILTIN_CODES.get(number, "General" if number == 0 else f"built-in {number}")
        return Style(code, scales(code), builtin)
    kind = max(format_kind(custom), builtin, key=KIND_RANK.__getitem__)
    return Style(custom, scales(custom), kind)


def _string_lengths(archive: _Archive) -> list[int]:
    """Return an upper bound on the length of each shared string, in calamine's order.

    Calamine counts an ``si`` by its local name wherever it stands, and ends a string at
    the first ``si`` end inside it, so a string inside a string refuses.
    """
    lengths: list[int] = []
    inside = [False]
    tally = Tally(member=SHARED_STRINGS)

    def found(local: str, _: dict[str, str]) -> None:
        if local == "si":
            if inside[0]:
                raise invalid(
                    "structure",
                    "The shared strings part has a string inside a string",
                    member=SHARED_STRINGS,
                )
            tally.add("shared_strings")
            lengths.append(0)
            inside[0] = True

    def ended(local: str) -> None:
        if local == "si":
            inside[0] = False

    def characters(data: str) -> None:
        if inside[0]:
            lengths[-1] += len(data)

    if archive.has(SHARED_STRINGS):
        handlers = {
            **_elements(SHARED_STRINGS, found, ended),
            "CharacterDataHandler": characters,
        }
        archive.read(SHARED_STRINGS, handlers)
    return lengths


class Book:
    """A workbook's shared parts, read once, and the sheets scanned after them.

    Every part lands in one archive under one count of bytes read, so sheets
    scanned from one book share a calamine workbook and the ``read_bytes`` bound.

    Attributes:
        sheets: Every sheet the workbook lists, in its order.
    """

    def __init__(self, data: bytes) -> None:
        """Read the archive's directory, its package parts and the workbook part.

        Raises:
            LayoutRefusal: ``layout_workbook_invalid`` or ``layout_bound_exceeded``.
        """
        self._archive = _Archive(data)
        for optional in (CONTENT_TYPES, PACKAGE_RELS):
            if self._archive.has(optional):
                self._archive.read(optional, _elements(optional))
        self._book = _book(self._archive)
        self._shared: tuple[list[Style], list[Style], list[int]] | None = None
        self._refused: tuple[str, str, dict[str, object]] | None = None
        self.sheets = tuple(
            SheetEntry(name, _kind(self._book.relation(rid)[0]), state != "visible")
            for name, rid, state in self._book.sheets
        )

    def scan(self, sheet: str) -> Parts:
        """Read and bound one sheet's part, and the styles and shared strings before the first.

        Raises:
            LayoutRefusal: ``layout_workbook_invalid``, ``layout_sheet_not_found`` or
                ``layout_bound_exceeded`` with the bound it passed.
        """
        member, hidden, styles = _sheet_member(self._book, sheet)
        if self._refused is not None:
            raise LayoutRefusal(*self._refused)
        if self._shared is None:
            try:
                found = _styles(self._archive, styles)
                self._shared = (found, style_reads(found), _string_lengths(self._archive))
            except LayoutRefusal as exc:
                # Kept as data: a kept exception would hold this book through its traceback.
                self._refused = (exc.code, str(exc), exc.context)
                raise
        scan = SheetScan(sheet, *self._shared)
        self._archive.read(member, scan.handlers(), bind=scan.bind)
        return Parts(hidden, self._book.date1904, scan.facts)

    def archive(self) -> bytes:
        """Return the archive of every part read."""
        return self._archive.archive()
