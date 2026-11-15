"""The xlsx parts a sheet is read from, bounded before calamine reads any of them.

Every part calamine reads is first read here, counted against the bounds and parsed with a
DTD refused, then copied into a stored archive that is all calamine ever sees.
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
from xml.parsers import expat

from app.core.layout_profile.refusal import LAYOUT_SHEET_NOT_FOUND, LayoutRefusal, echo
from app.core.layout_profile.xlsx_bounds import Tally, check, integer, invalid
from app.core.layout_profile.xlsx_sheet import (
    XML_TRUE,
    Handlers,
    SheetFacts,
    SheetScan,
    local_name,
)

REPORTED_SHEET_LIMIT = 20
_CHUNK = 1024 * 1024
CONTENT_TYPES = "[Content_Types].xml"
PACKAGE_RELS = "_rels/.rels"
WORKBOOK = "xl/workbook.xml"
WORKBOOK_RELS = "xl/_rels/workbook.xml.rels"
STYLES = "xl/styles.xml"
SHARED_STRINGS = "xl/sharedStrings.xml"
_SCALING_BUILTINS = {9: "0%", 10: "0.00%"}
_FORMAT_LITERAL = re.compile(r'"[^"]*"|\\.|\[[^\]]*\]|_.|\*.')
_THOUSANDS_SCALE = re.compile(r"[0#?],+(?![0#?,])")
_END = struct.Struct("<4s4H2LH")
_END_SIGNATURE = b"PK\x05\x06"
_ZIP64_LOCATOR = b"PK\x06\x07"
_MAX_COMMENT = 0xFFFF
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


def scales(code: str) -> bool:
    """Return whether a number format shows a value other than the stored one: ``%`` or ``,``."""
    bare = _FORMAT_LITERAL.sub("", code)
    return "%" in bare or _THOUSANDS_SCALE.search(bare) is not None


@dataclass(frozen=True)
class Parts:
    """A bounded workbook: the stored archive calamine reads and what calamine cannot say.

    Attributes:
        archive: A stored ZIP of exactly the parts read here.
        sheet_hidden: Whether the workbook marks the sheet hidden or very hidden.
        date1904: Whether the workbook counts dates from 1904.
        facts: The sheet's cell facts.
    """

    archive: bytes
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
        self.output = io.BytesIO()
        self.copy = zipfile.ZipFile(self.output, "w", zipfile.ZIP_STORED)

    def has(self, name: str) -> bool:
        return name.casefold() in self.infos

    def read(self, name: str, handlers: Handlers) -> None:
        """Parse one part into ``handlers`` and copy it, or refuse it.

        Raises:
            LayoutRefusal: When the part is missing, ambiguous, encrypted, corrupt, past a
                bound, not well-formed XML, or declares a DTD.
        """
        infos = self.infos.get(name.casefold(), [])
        if len(infos) != 1:
            failure = "member_missing" if not infos else "member_duplicate"
            raise invalid(
                failure, f"The workbook has {len(infos)} parts named {name!r}", member=name
            )
        info = infos[0]
        if info.flag_bits & 0x1:
            raise invalid("encrypted", f"The workbook part {name!r} is encrypted", member=name)
        parser = _parser(name, handlers)
        size = 0
        try:
            with self.zip.open(info) as stream, self.copy.open(name, "w") as copy:
                while chunk := stream.read(_CHUNK):
                    size += len(chunk)
                    check("member_bytes", size, member=name)
                    check("read_bytes", self.read_bytes + size, member=name)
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
        self.read_bytes += size

    def archive(self) -> bytes:
        self.copy.close()
        return self.output.getvalue()


def _parser(name: str, handlers: Handlers) -> expat.XMLParserType:
    def refuse(*_: object) -> None:
        raise invalid("dtd", f"The workbook part {name!r} declares a DTD or an entity", member=name)

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartDoctypeDeclHandler = refuse
    parser.EntityDeclHandler = refuse
    parser.buffer_text = True
    for handler, function in handlers.items():
        setattr(parser, handler, function)
    return parser


def _sheet_member(archive: _Archive, sheet: str) -> tuple[str, bool, bool]:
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
        elif local == "workbookPr":
            epoch["date1904"] = attrs.get("date1904") in XML_TRUE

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
    match = next((entry for entry in sheets if entry[0] == sheet), None)
    if match is None:
        names = [echo(entry[0]) for entry in sheets[:REPORTED_SHEET_LIMIT]]
        raise LayoutRefusal(
            LAYOUT_SHEET_NOT_FOUND,
            f"The workbook has no sheet named {sheet!r}",
            {"sheet": sheet, "sheets": names, "sheet_count": len(sheets)},
        )
    kind, target, mode = relations.get(match[1] or "", ("", "", None))
    if not target or mode == "External":
        raise invalid("sheet_part", f"Sheet {sheet!r} names no part of the workbook", sheet=sheet)
    if not kind.endswith("/worksheet"):
        raise LayoutRefusal(
            LAYOUT_SHEET_NOT_FOUND,
            f"Sheet {sheet!r} is a {kind.rpartition('/')[2] or 'part'}, not a worksheet of cells",
            {"sheet": sheet, "kind": echo(kind.rpartition("/")[2])},
        )
    if target.startswith("/"):
        member = target[1:]
    else:
        member = target if target.startswith("xl/") else f"xl/{target}"
    return member, match[2] != "visible", epoch["date1904"]


def _scaling_styles(archive: _Archive) -> dict[int, str]:
    custom: dict[int, str] = {}
    styles: list[int] = []
    inside = {"numFmts": False, "cellXfs": False}
    tally = Tally(member=STYLES)

    def found(local: str, attrs: dict[str, str]) -> None:
        if local in inside:
            inside[local] = True
        elif local == "numFmt" and inside["numFmts"]:
            tally.add("number_formats")
            number = integer(attrs.get("numFmtId", ""), "a number format id", member=STYLES)
            custom[number] = attrs.get("formatCode", "")
        elif local == "xf" and inside["cellXfs"]:
            tally.add("styles")
            styles.append(integer(attrs.get("numFmtId", "0"), "a number format id", member=STYLES))

    def ended(local: str) -> None:
        if local in inside:
            inside[local] = False

    if archive.has(STYLES):
        archive.read(STYLES, _elements(STYLES, found, ended))
    codes = _SCALING_BUILTINS | custom
    scaling = {number: code for number, code in codes.items() if scales(code)}
    return {index: scaling[number] for index, number in enumerate(styles) if number in scaling}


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


def read_parts(data: bytes, sheet: str) -> Parts:
    """Read and bound the parts calamine needs for one sheet, and that sheet's cell facts.

    Raises:
        LayoutRefusal: ``layout_workbook_invalid``, ``layout_sheet_not_found`` or
            ``layout_bound_exceeded`` with the bound it passed.
    """
    archive = _Archive(data)
    for optional in (CONTENT_TYPES, PACKAGE_RELS):
        if archive.has(optional):
            archive.read(optional, _elements(optional))
    member, hidden, date1904 = _sheet_member(archive, sheet)
    scaling = _scaling_styles(archive)
    scan = SheetScan(sheet, scaling, _string_lengths(archive))
    archive.read(member, scan.handlers())
    return Parts(archive.archive(), hidden, date1904, scan.facts)
