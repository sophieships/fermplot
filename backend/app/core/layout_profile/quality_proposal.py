"""Identify status fields first, then pair them with the proposed measurements."""

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import replace

from app.core.layout_profile.column_names import COMMENT_NAME, TAG_NAME
from app.core.layout_profile.proposal import Cell, Option, Proposal, Question
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.source_quality import WORD, status
from app.core.layout_profile.vessels import value_roles

QUALITY_NAME = re.compile(
    r"(?<![a-z])(?:(?:data[ _-]?)?quality(?:[ _-]?code)?|qualit[äé]t?|qc)(?![a-z])", re.I
)
_STATUS = re.compile(r"(?<![a-z])status(?![a-z])", re.I)
_UNIT = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
_FAULT = re.compile(r"\b(?:disconnect(?:ed)?|failure|failed|bad input|sensor error)\b", re.I)
SENTINEL = re.compile(r"[+-]?9{3,}(?:[.,]0+)?$")


def _name(text: str) -> str:
    name = _STATUS.sub("", QUALITY_NAME.sub("", _UNIT.sub("", text)))
    return name.strip(" ._-/").casefold().removesuffix(".pv")


def _status_columns(header: Sequence[str]) -> set[int]:
    # Program status can also be a number. Only a bare status or a matching
    # channel name gives numeric codes a measurement to describe.
    names = {_name(h) for h in header if not _STATUS.search(h)}
    return {
        p for p, h in enumerate(header) if _STATUS.search(h) and (not _name(h) or _name(h) in names)
    }


def _pairs(
    header: Sequence[str], values: list[int], columns: list[int]
) -> tuple[list[list[int]], list[int]]:
    paired = {}
    for q in columns:
        matches = [p for p in values if _name(header[p]) == _name(header[q])]
        if len(matches) == 1 and matches[0] not in paired:
            paired[matches[0]] = q
    free = [p for p in values if p not in paired]
    remaining = [q for q in columns if q not in paired.values()]
    if len(remaining) == 1 and (
        not _name(header[remaining[0]]) or not QUALITY_NAME.search(header[remaining[0]])
    ):
        paired.update(dict.fromkeys(free, remaining[0]))
        remaining = []
    elif len(columns) == len(values) > 1 and all(
        p + 1 in columns and paired.get(p, p + 1) == p + 1 for p in values
    ):
        paired = {p: p + 1 for p in values}
        remaining = []
    return [[p, q] for p, q in paired.items()], remaining


def quality_signal(header: Sequence[str], rows: Iterable[Sequence[str]]) -> bool:
    if any(QUALITY_NAME.search(name) for name in header):
        return True
    status_fields = _status_columns(header)
    seen = set()
    for row in rows:
        for p, cell in enumerate(row):
            token = cell.strip()
            if (
                WORD.match(token)
                and status(token, None) != "good"
                or (
                    p in status_fields
                    and (status(token, None) != "unknown" or token.casefold() in {"true", "false"})
                )
            ):
                return True
            if SENTINEL.fullmatch(token):
                if (p, token) in seen or any(_FAULT.search(t) for t in row):
                    return True
                seen.add((p, token))
    return False


class QualityReview:
    def __init__(self, sheet: Sheet) -> None:
        self.sheet = sheet
        self.columns = {}
        status_fields = _status_columns(sheet.header)
        for q, name in enumerate(sheet.header):
            labels = {t.strip().casefold() for _, t in sheet.cells(q) if t.strip()}
            if COMMENT_NAME.search(name) or (
                len(labels) == 1
                and TAG_NAME.search(name)
                and status(next(iter(labels)), None) == "good"
            ):
                continue
            if QUALITY_NAME.search(name) or (
                labels
                and (
                    all(WORD.match(t) for t in labels)
                    or (
                        q in status_fields
                        and any(
                            status(t, None) != "unknown" or t in {"true", "false"} for t in labels
                        )
                    )
                )
            ):
                self.columns[q] = labels

    def _placeholders(self, columns: Sequence[int]) -> list[tuple[int, str, int]]:
        found = []
        for p in columns:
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
        values = list(value_roles(draft, all_options=True))
        pairs, ambiguous = _pairs(self.sheet.header, values, list(self.columns))
        paired = {p for p, _ in pairs}
        free = [p for p in values if p not in paired]
        if pairs:
            fields["quality.pairs"] = pairs
        if self.columns and values:
            labels = {t for labels in self.columns.values() for t in labels}
            evidence = tuple(
                Cell(
                    self.sheet.header_index + 1,
                    p,
                    f"{self.sheet.header[p]} · {', '.join(sorted(words)[:4])}",
                )
                for p, words in self.columns.items()
            )
            if ambiguous:
                choices = [
                    Option(
                        f"apply{q}",
                        f"Use column {q + 1} for all unpaired measurements",
                        {"quality.pairs": [*pairs, *[[p, q] for p in free]]},
                    )
                    for q in ambiguous
                ]
                choices.append(Option("ignore", "Not a sensor quality", {"quality.pairs": pairs}))
                questions.append(
                    Question("pair", "shape", tuple(ambiguous), tuple(choices), evidence)
                )
            binary = {"0", "1", "0.0", "1.0", "true", "false"}
            switches = tuple(
                q
                for q, words in self.columns.items()
                if words & binary and not any(t[0].isdigit() for t in words - binary)
            )
            if switches:
                options = tuple(
                    Option(
                        f"zero_{meaning}",
                        f"0 or False means {meaning}",
                        {"quality.zero_good": [[q, meaning == "good"] for q in switches]},
                    )
                    for meaning in ("bad", "good")
                )
                marks = tuple(c for c in evidence if c.column in switches)
                questions.append(Question("quality", "shape", switches, options, marks))
            if not labels or any(status(t, None) == "unknown" for t in labels - binary):
                options = (
                    Option(
                        "flag",
                        "Keep unknown readings and flag them",
                        {"quality.unknown": "questionable"},
                    ),
                    Option(
                        "exclude",
                        "Leave out readings with unknown codes",
                        {"quality.unknown": "bad"},
                    ),
                    Option("ignore", "Not a sensor quality", {"quality.pairs": []}),
                )
                questions.append(
                    Question("unknown", "shape", tuple(self.columns), options, evidence)
                )
        extremes = self._placeholders(free)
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
