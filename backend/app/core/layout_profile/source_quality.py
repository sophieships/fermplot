"""Apply the instrument's quality to individual cells before numeric parsing."""

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.core.layout_profile.columns import SourceQuality
from app.core.layout_profile.workbook_cells import Cell, cell_text

WORD = re.compile(
    r"^(good|ok|bad|invalid|failed|error|disconnected|questionable|uncertain|suspect)\b", re.I
)


def status(text: str, zero_good: bool | None, *, opc: bool = True) -> str:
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
    if opc and re.fullmatch(r"[0-9]{1,3}", label) and int(label) < 256:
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
        self.uncertain = set(rule.uncertain_codes)
        self.exclude = set(rule.exclude)
        self.marks: dict[tuple[int, str], _Summary] = defaultdict(_Summary)
        self.suspect = False

    def exclusion(self, index: int, position: int, cells: Sequence[Cell]) -> str | None:
        self.suspect = False
        if not (self.pairs or self.exclude) or not cell_text(cells[position]).strip():
            return None
        quality = self.pairs.get(position)
        result = (
            "good"
            if quality is None
            else status(
                cell_text(cells[quality]),
                self.zero_good.get(quality),
                opc=quality not in self.uncertain,
            )
        )
        if result == "unknown":
            if self.unknown == "bad":
                return "unknown quality code"
            result = self.unknown
        if result == "bad":
            return "marked bad by the instrument"
        if self.exclude and (position, cell_text(cells[position]).strip()) in self.exclude:
            return "confirmed missing code"
        if result == "good":
            return None
        summary = self.marks[(position, result)]
        summary.count += 1
        if len(summary.rows) < 20:
            summary.rows.append(index + 1)
        self.suspect = True
        return None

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
