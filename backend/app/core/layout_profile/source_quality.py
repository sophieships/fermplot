"""Apply the instrument's quality to individual cells before numeric parsing."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Annotated

from pydantic import Field

from app.core.layout_profile.grammar_model import GrammarModel
from app.core.layout_profile.refusal import LAYOUT_PROFILE_INVALID, LayoutRefusal, echo
from app.core.layout_profile.workbook_cells import Cell, cell_text

Position = Annotated[int, Field(ge=0)]


class SourceQuality(GrammarModel):
    pairs: tuple[tuple[Position, Position], ...] = ()
    exclude: tuple[tuple[Position, str], ...] = ()
    zero_good: bool = False

    def validate_positions(self, width: int) -> None:
        if any(max(p, q) >= width or p == q for p, q in self.pairs) or any(
            p >= width for p, _ in self.exclude
        ):
            raise ValueError("a quality rule names an invalid column")


def status(text: str, zero_good: bool) -> str:
    label = text.strip().casefold()
    if label in {"0", "0.0"}:
        return "good" if zero_good else "bad"
    if label in {"good", "ok", "192", "192.0"}:
        return "good"
    if label in {"questionable", "uncertain", "suspect", "64", "64.0"}:
        return "questionable"
    if label in {
        "bad",
        "bad input",
        "bad quality",
        "invalid",
        "failed",
        "error",
        "disconnected",
    } or label.startswith("bad "):
        return "bad"
    return "unknown"


@dataclass
class _Summary:
    count: int = 0
    rows: list[int] = field(default_factory=list)


class SourceMarks:
    def __init__(self, policy: SourceQuality | None) -> None:
        rule = policy or SourceQuality()
        self.pairs = dict(rule.pairs)
        self.zero_good = rule.zero_good
        self.exclude = set(rule.exclude)
        self.marks: dict[tuple[int, str], _Summary] = defaultdict(_Summary)
        self.suspect = False

    def skip(self, index: int, position: int, cells: Sequence[Cell]) -> bool:
        self.suspect = False
        quality = self.pairs.get(position)
        if quality is not None:
            text = cell_text(cells[quality])
            result = status(text, self.zero_good)
            if result == "unknown":
                raise LayoutRefusal(
                    LAYOUT_PROFILE_INVALID,
                    f"Check quality {echo(text)!r} in row {index + 1}.",
                    {"row": index + 1, "column_position": quality, "value": echo(text)},
                )
        else:
            result = "good"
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
