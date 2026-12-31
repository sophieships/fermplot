"""Pair source quality fields with measurements and ask about ambiguous codes."""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace

from app.core.layout_profile.column_names import UNIT_NAME
from app.core.layout_profile.proposal import Cell, Option, Proposal, Question
from app.core.layout_profile.refusal import LAYOUT_NOT_TABULAR, LayoutRefusal
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.source_quality import status

QUALITY_NAME = re.compile(r"(?<![a-z])(?:quality(?:[ _-]?code)?|qualit[äé]t?|qc)(?![a-z])", re.I)
_UNIT = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
_FAULT = re.compile(r"\b(?:disconnect(?:ed)?|failure|failed|bad input|sensor error)\b", re.I)
SENTINEL = re.compile(r"[+-]?9{3,}(?:[.,]0+)?$")


def _name(text: str) -> str:
    return _UNIT.sub("", text).strip(" ._-/").casefold()


def _pairs(sheet: Sheet) -> dict[int, int]:
    pairs = {}
    for q, header in enumerate(sheet.header):
        if not QUALITY_NAME.search(header):
            continue
        labels = {t.strip() for _, t in sheet.cells(q) if t.strip()}
        if not labels or all(status(t, False) == "unknown" for t in labels):
            continue
        name = _name(QUALITY_NAME.sub("", header))
        matches = (
            [p for p, h in enumerate(sheet.header) if p != q and _name(h) == name] if name else []
        )
        if not name:
            p = q - 1
            while p >= 0 and UNIT_NAME.fullmatch(sheet.header[p]):
                p -= 1
            if p >= 0:
                matches = [p]
        if name and not matches and all(status(t, False) == "good" for t in labels):
            continue
        if len(matches) != 1 or matches[0] in pairs:
            raise LayoutRefusal(
                LAYOUT_NOT_TABULAR,
                f"Name the channel for quality column {q + 1}.",
                {"column_position": q, "reason": "quality_column"},
            )
        pairs[matches[0]] = q
    return pairs


class QualityReview:
    def __init__(self, sheet: Sheet) -> None:
        self.sheet = sheet
        self.pairs = _pairs(sheet)
        self.columns = set(self.pairs.values())
        labels = {t.strip() for p in self.columns for _, t in sheet.cells(p)}
        self.ask_zero = bool(labels.intersection({"0", "0.0"})) and not labels.intersection(
            {"192", "192.0"}
        )

    def readings(self) -> Sheet:
        if not self.pairs:
            return self.sheet
        rows = []
        for index, cells in self.sheet.rows:
            checked = cells.copy()
            for p, q in self.pairs.items():
                if status(cells[q], self.ask_zero) == "bad":
                    checked[p] = ""
            rows.append((index, checked))
        return replace(self.sheet, rows=tuple(rows))

    def _placeholders(self, columns: Sequence[int]) -> list[tuple[int, str, int]]:
        found = []
        for p in columns:
            if p in self.pairs:
                continue
            hits = Counter(
                t.strip() for _, t in self.sheet.cells(p) if SENTINEL.fullmatch(t.strip())
            )
            for text, count in hits.items():
                if count < 2 and not any(
                    cells[p].strip() == text and any(_FAULT.search(t) for t in cells)
                    for _, cells in self.sheet.rows
                ):
                    continue
                row = next(i for i, cells in self.sheet.rows if cells[p].strip() == text)
                found.append((p, text, row))
        return found

    def apply(self, draft: Proposal) -> Proposal:
        fields = dict(draft.fields)
        questions = list(draft.questions)
        if self.pairs:
            fields["quality.pairs"] = [[p, q] for p, q in self.pairs.items()]
        if self.ask_zero:
            options = (
                Option(
                    "zero_bad", "Zero means bad · omit the reading", {"quality.zero_good": False}
                ),
                Option(
                    "zero_good", "Zero means good · keep the reading", {"quality.zero_good": True}
                ),
            )
            evidence = tuple(
                Cell(self.sheet.header_index + 1, p, self.sheet.header[p])
                for p in sorted(self.columns)
            )
            questions.append(
                Question("quality", "shape", tuple(sorted(self.columns)), options, evidence)
            )
        values = [
            int(k[8:])
            for k, v in fields.items()
            if k.startswith("columns.") and v["role"] == "value"
        ]
        extremes = self._placeholders(values)
        if extremes:
            exclude = [[p, text] for p, text, _ in extremes]
            options = (
                Option("omit", "Missing readings · leave them out", {"quality.exclude": exclude}),
                Option("keep", "Measured values · keep them", {"quality.exclude": []}),
            )
            evidence = tuple(
                Cell(i + 1, p, f"{self.sheet.header[p]} · row {i + 1} · {text}")
                for p, text, i in extremes
            )
            questions.append(Question("placeholder", "shape", tuple(values), options, evidence))
        return replace(draft, fields=fields, questions=tuple(questions))
