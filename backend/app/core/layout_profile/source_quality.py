"""Apply the instrument's quality to individual cells before numeric parsing."""

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import Field

from app.core.layout_profile.grammar_model import GrammarModel
from app.core.layout_profile.workbook_cells import Cell, cell_text

Position = Annotated[int, Field(ge=0)]


class SourceQuality(GrammarModel):
    pairs: tuple[tuple[Position, Position], ...] = ()
    exclude: tuple[tuple[Position, str], ...] = ()
    zero_good: tuple[tuple[Position, bool], ...] = ()
    unknown: Literal["questionable", "bad"] = "questionable"

    def validate_positions(self, width: int) -> None:
        if any(max(p, q) >= width or p == q for p, q in self.pairs) or any(
            p >= width for p, _ in (*self.exclude, *self.zero_good)
        ):
            raise ValueError("a quality rule names an invalid column")


WORD = re.compile(
    r"^(good|ok|bad|invalid|failed|error|disconnected|questionable|uncertain|suspect)\b", re.I
)


def status(text: str, zero_good: bool | None) -> str:
    label = text.strip().casefold()
    if word := WORD.match(label):
        if word[1] in {"good", "ok"}:
            return "good"
        if word[1] in {"questionable", "uncertain", "suspect"}:
            return "questionable"
        return "bad"
    label = label.removesuffix(".0")
    if zero_good is not None and label in {"0", "1", "false", "true"}:
        return "good" if (label in {"0", "false"}) == zero_good else "bad"
    if re.fullmatch(r"[0-9]{1,3}", label) and int(label) < 256:
        return ("bad", "questionable", "unknown", "good")[int(label) >> 6]
    return "unknown"


@dataclass
class _Summary:
    count: int = 0
    rows: list[int] = field(default_factory=list)


class SourceMarks:
    def __init__(self, policy: SourceQuality | None) -> None:
        rule = policy or SourceQuality()
        self.pairs = dict(rule.pairs)
        self.zero_good = dict(rule.zero_good)
        self.unknown = rule.unknown
        self.exclude = set(rule.exclude)
        self.marks: dict[tuple[int, str], _Summary] = defaultdict(_Summary)
        self.suspect = False

    def skip(self, index: int, position: int, cells: Sequence[Cell]) -> bool:
        self.suspect = False
        if not (self.pairs or self.exclude) or not cell_text(cells[position]).strip():
            return False
        quality = self.pairs.get(position)
        result = (
            "good"
            if quality is None
            else status(cell_text(cells[quality]), self.zero_good.get(quality))
        )
        if result == "unknown":
            result = self.unknown
        if self.exclude and (position, cell_text(cells[position]).strip()) in self.exclude:
            result = "placeholder"
        if result == "good":
            return False
        summary = self.marks[(position, result)]
        summary.count += 1
        if len(summary.rows) < 20:
            summary.rows.append(index + 1)
        self.suspect = result == "questionable"
        return not self.suspect

    def accounting(self) -> dict[str, object]:
        return (
            {
                "source_marks": [
                    {"column": p, "reason": reason, "count": summary.count, "rows": summary.rows}
                    for (p, reason), summary in self.marks.items()
                ]
            }
            if self.marks
            else {}
        )
