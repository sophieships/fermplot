"""The xlsx parts a sheet is read from, bounded, and the cell facts calamine does not expose.

Every part calamine reads is first read here, counted against the bounds and parsed with a
DTD refused, then copied into a stored archive that is all calamine ever sees.
"""

from __future__ import annotations

import io
import lzma
import re
import zipfile
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from xml.parsers import expat

from app.core.layout_profile.grammar import MAX_COLUMNS
from app.core.layout_profile.refusal import (
    LAYOUT_SHEET_NOT_FOUND,
    LAYOUT_WORKBOOK_INVALID,
    LayoutRefusal,
    bound_refusal,
    echo,
)

MAX_MEMBERS = 1_024
MAX_MEMBER_BYTES = 96 * 1024 * 1024
MAX_READ_BYTES = 128 * 1024 * 1024
MAX_CELLS = 4_000_000
MAX_MERGES = 10_000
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
_REFERENCE = re.compile(r"([A-Za-z]{1,3})([0-9]{1,7})", re.ASCII)
_TRUE = frozenset({"1", "true"})
_ZIP_ERRORS = (
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    NotImplementedError,
    EOFError,
    OSError,
)

Position = tuple[int, int]
Handlers = Mapping[str, Callable[..., None]]


def invalid(failure: str, message: str, **context: object) -> LayoutRefusal:
    """Refuse bytes that are not a workbook calamine and this reader can both read."""
    return LayoutRefusal(LAYOUT_WORKBOOK_INVALID, message, {"failure": failure, **context})


def column_letters(column: int) -> str:
    """Return the letters of a zero-based column, ``A`` for 0."""
    letters = ""
    column += 1
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def bound_cells(sheet: str, last_row: int, left: int, right: int) -> None:
    """Refuse a sheet whose rows from row 1 to ``last_row``, times its columns, pass the bound.

    Raises:
        LayoutRefusal: ``layout_bound_exceeded`` (``cells``).
    """
    cells = (last_row + 1) * (right - left + 1)
    if cells > MAX_CELLS:
        raise bound_refusal("cells", MAX_CELLS, cells, sheet=sheet)


def scales(code: str) -> bool:
    """Return whether a number format shows a value other than the stored one: ``%`` or ``,``."""
    bare = _FORMAT_LITERAL.sub("", code)
    return "%" in bare or _THOUSANDS_SCALE.search(bare) is not None


@dataclass
class SheetFacts:
    """What the sheet's XML says that calamine's values do not.

    Attributes:
        errors: The text of each error cell, by zero-based (row, column).
        uncached: The formula cells with no cached value.
        scaled: Each number cell whose display format scales it, with the format.
        hidden_rows: Zero-based rows marked hidden.
        hidden_columns: Zero-based inclusive column spans marked hidden.
        extent: The last row and the first and last columns of any cell with content.
        merges: How many merged ranges the sheet declares.
    """

    errors: dict[Position, str] = field(default_factory=dict)
    uncached: set[Position] = field(default_factory=set)
    scaled: dict[Position, str] = field(default_factory=dict)
    hidden_rows: set[int] = field(default_factory=set)
    hidden_columns: list[tuple[int, int]] = field(default_factory=list)
    extent: tuple[int, int, int] | None = None
    merges: int = 0

    def column_hidden(self, column: int) -> bool:
        """Return whether a zero-based column lies in a hidden span."""
        return any(first <= column <= last for first, last in self.hidden_columns)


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


def _local(name: str) -> str:
    return name.rpartition(" ")[2]


class _SheetScan:
    def __init__(self, sheet: str, scaling: dict[int, str]) -> None:
        self.sheet = sheet
        self.scaling = scaling
        self.facts = SheetFacts()
        self.row = -1
        self.column = -1
        self.cell: Position | None = None
        self.kind = "n"
        self.style = 0
        self.content = self.formula = self.cached = self.in_value = False
        self.text: list[str] = []

    def handlers(self) -> Handlers:
        return {
            "StartElementHandler": self.start,
            "EndElementHandler": self.end,
            "CharacterDataHandler": self.characters,
        }

    def start(self, name: str, attrs: dict[str, str]) -> None:
        local = _local(name)
        if local == "row":
            self.row = self._number(attrs.get("r"), self.row + 1) - 1
            self.column = -1
            if attrs.get("hidden") in _TRUE:
                self.facts.hidden_rows.add(self.row)
        elif local == "c":
            self._open_cell(attrs)
        elif self.cell is not None and local in ("v", "is"):
            self.content = self.cached = True
            self.in_value = local == "v"
            self.text = []
        elif self.cell is not None and local == "f":
            self.content = self.formula = True
        elif local == "mergeCell":
            self.facts.merges += 1
            if self.facts.merges > MAX_MERGES:
                raise bound_refusal("merges", MAX_MERGES, self.facts.merges, sheet=self.sheet)
        elif local == "col" and attrs.get("hidden") in _TRUE:
            first = self._number(attrs.get("min"), 1)
            self.facts.hidden_columns.append((first - 1, self._number(attrs.get("max"), first) - 1))

    def end(self, name: str) -> None:
        local = _local(name)
        if local == "v":
            self.in_value = False
        elif local == "c" and self.cell is not None:
            self._close_cell(self.cell)
            self.cell = None

    def characters(self, data: str) -> None:
        if self.in_value:
            self.text.append(data)

    def _number(self, text: str | None, default: int) -> int:
        if text is None:
            return default
        if not text.isdecimal() or int(text) < 1:
            raise invalid(
                "reference", f"Sheet {self.sheet!r} has an invalid position {echo(text)!r}"
            )
        return int(text)

    def _open_cell(self, attrs: dict[str, str]) -> None:
        reference = attrs.get("r")
        if reference is None:
            self.column += 1
        else:
            match = _REFERENCE.fullmatch(reference)
            if match is None:
                raise invalid(
                    "reference",
                    f"Sheet {self.sheet!r} has an invalid cell reference {echo(reference)!r}",
                )
            letters, digits = match.groups()
            self.row = self._number(digits, 1) - 1
            self.column = (
                sum(
                    (ord(letter) - 64) * 26**power
                    for power, letter in enumerate(reversed(letters.upper()))
                )
                - 1
            )
        self.cell = (self.row, self.column)
        self.kind = attrs.get("t", "n")
        self.style = int(attrs["s"]) if attrs.get("s", "").isdecimal() else 0
        self.content = self.formula = self.cached = self.in_value = False

    def _close_cell(self, cell: Position) -> None:
        if not self.content:
            return
        row, column = cell
        if column >= MAX_COLUMNS:
            raise bound_refusal("columns", MAX_COLUMNS, column + 1, sheet=self.sheet, row=row + 1)
        facts = self.facts
        if facts.extent is None:
            facts.extent = (row, column, column)
        else:
            last, left, right = facts.extent
            facts.extent = (max(last, row), min(left, column), max(right, column))
        if self.formula and not self.cached:
            facts.uncached.add(cell)
        elif self.kind == "e":
            facts.errors[cell] = "".join(self.text)
        elif self.kind == "n" and self.style in self.scaling:
            facts.scaled[cell] = self.scaling[self.style]


class _Archive:
    def __init__(self, data: bytes) -> None:
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
            infos = self.zip.infolist()
        except _ZIP_ERRORS as exc:
            raise invalid(
                "zip", f"The file is not a readable ZIP archive: {echo(str(exc))}"
            ) from exc
        if len(infos) > MAX_MEMBERS:
            raise bound_refusal("members", MAX_MEMBERS, len(infos))
        self.infos: dict[str, list[zipfile.ZipInfo]] = {}
        for info in infos:
            self.infos.setdefault(info.filename.casefold(), []).append(info)
        self.read_bytes = 0
        self.output = io.BytesIO()
        self.copy = zipfile.ZipFile(self.output, "w", zipfile.ZIP_STORED)

    def has(self, name: str) -> bool:
        return name.casefold() in self.infos

    def read(self, name: str, handlers: Handlers | None = None) -> None:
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
        parser = _parser(name, handlers or {})
        size = 0
        try:
            with self.zip.open(info) as stream, self.copy.open(name, "w") as copy:
                while chunk := stream.read(_CHUNK):
                    size += len(chunk)
                    if size > MAX_MEMBER_BYTES:
                        raise bound_refusal("member_bytes", MAX_MEMBER_BYTES, size, member=name)
                    if self.read_bytes + size > MAX_READ_BYTES:
                        raise bound_refusal(
                            "read_bytes", MAX_READ_BYTES, self.read_bytes + size, member=name
                        )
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


def _elements(found: Callable[[str, dict[str, str]], None]) -> Handlers:
    def start(name: str, attrs: dict[str, str]) -> None:
        found(name.rpartition(" ")[2], attrs)

    return {"StartElementHandler": start}


def _sheet_member(archive: _Archive, sheet: str) -> tuple[str, bool, bool]:
    sheets: list[tuple[str, str | None, str]] = []
    epoch = {"date1904": False}

    def book(local: str, attrs: dict[str, str]) -> None:
        if local == "sheet":
            rid = next((v for k, v in attrs.items() if k.endswith(" id")), None)
            sheets.append((attrs.get("name", ""), rid, attrs.get("state", "visible")))
        elif local == "workbookPr":
            epoch["date1904"] = attrs.get("date1904") in _TRUE

    relations: dict[str, tuple[str, str, str | None]] = {}

    def rels(local: str, attrs: dict[str, str]) -> None:
        if local == "Relationship":
            relations[attrs.get("Id", "")] = (
                attrs.get("Type", ""),
                attrs.get("Target", ""),
                attrs.get("TargetMode"),
            )

    archive.read(WORKBOOK, _elements(book))
    archive.read(WORKBOOK_RELS, _elements(rels))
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
    codes: dict[int, str] = dict(_SCALING_BUILTINS)
    custom: dict[int, str] = {}
    styles: list[int] = []
    inside = {"cellXfs": False}

    def start(name: str, attrs: dict[str, str]) -> None:
        local = name.rpartition(" ")[2]
        if local == "numFmt" and attrs.get("numFmtId", "").isdecimal():
            custom[int(attrs["numFmtId"])] = attrs.get("formatCode", "")
        elif local == "cellXfs":
            inside["cellXfs"] = True
        elif local == "xf" and inside["cellXfs"]:
            number = attrs.get("numFmtId", "0")
            styles.append(int(number) if number.isdecimal() else 0)

    def end(name: str) -> None:
        if name.rpartition(" ")[2] == "cellXfs":
            inside["cellXfs"] = False

    if archive.has(STYLES):
        archive.read(STYLES, {"StartElementHandler": start, "EndElementHandler": end})
    for number, code in custom.items():
        codes[number] = code
    return {
        index: codes[number]
        for index, number in enumerate(styles)
        if number in codes and scales(codes[number])
    }


def read_parts(data: bytes, sheet: str) -> Parts:
    """Read and bound the parts calamine needs for one sheet, and that sheet's cell facts.

    Raises:
        LayoutRefusal: ``layout_workbook_invalid``, ``layout_sheet_not_found`` or
            ``layout_bound_exceeded`` (``members``, ``member_bytes``, ``read_bytes``,
            ``columns``, ``merges`` or ``cells``).
    """
    archive = _Archive(data)
    for optional in (CONTENT_TYPES, PACKAGE_RELS):
        if archive.has(optional):
            archive.read(optional)
    member, hidden, date1904 = _sheet_member(archive, sheet)
    scan = _SheetScan(sheet, _scaling_styles(archive))
    if archive.has(SHARED_STRINGS):
        archive.read(SHARED_STRINGS)
    archive.read(member, scan.handlers())
    if scan.facts.extent is not None:
        bound_cells(sheet, *scan.facts.extent)
    return Parts(archive.archive(), hidden, date1904, scan.facts)
