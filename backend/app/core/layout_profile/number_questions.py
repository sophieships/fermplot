"""Decimal and grouping choices supported by a table's numeric cells."""

from typing import Any

from app.core.layout_profile.clock_questions import clocks_for
from app.core.layout_profile.numbers import decimal_evidence, measurement_token, single_group
from app.core.layout_profile.proposal import Cell, Option, Question
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.time_typing import EVIDENCE_CELLS, Cells, is_number


def _mixed_integers(cells: Cells) -> bool:
    integer = fraction = False
    for _, text in cells:
        token = measurement_token(text).lstrip("+-")
        integer |= token.isdigit() and bool(token.strip("0"))
        fraction |= "." in token and single_group(text, ",")
        if integer and fraction:
            return True
    return False


class NumberQuestions:
    def __init__(
        self,
        sheet: Sheet,
        filled: list[Cells],
        fields: dict[str, Any],
        evidence: dict[str, tuple[Cell, ...]],
        questions: list[Question],
    ) -> None:
        self.defaults: list[Question] = []
        self.filled = filled
        self.questions = questions
        comma_count, point_count, ambiguous, commas, points = decimal_evidence(
            self.filled, sheet.typed, EVIDENCE_CELLS
        )
        decimal = "," if comma_count > point_count else "."
        self.shown = tuple(commas + points)
        self.ambiguous = ambiguous
        self.mixed = bool(comma_count and point_count)
        if self.mixed:
            self.decimal = decimal
            return
        if self.shown and not (comma_count or point_count):
            decimal = "," if commas else "."
            other = "." if commas else ","
            options = [
                Option(decimal, f"Decimal {decimal!r}", {"number.decimal": decimal}),
                Option(
                    "grouping", "Digit grouping", {"number.decimal": other, "number.grouping": True}
                ),
            ]
            if (
                fields.get("container.delimiter") == "comma"
                and not commas
                and not any(_mixed_integers(cells) for cells in filled)
            ):
                fields["number.decimal"] = "."
                evidence["number.decimal"] = self.shown
                self.defaults.append(Question("decimal", "decimal", (), tuple(options), self.shown))
            else:
                questions.append(Question("", "decimal", (), tuple(options), self.shown))
        else:
            mark = "," if decimal == "." else "."
            if mark in ambiguous:
                questions.append(
                    Question(
                        "",
                        "decimal",
                        (),
                        (
                            Option(
                                "omit",
                                f"Leave out ambiguous {mark!r} values",
                                {"number.grouping": False},
                            ),
                            Option(
                                "grouping", f"Use {mark!r} for thousands", {"number.grouping": True}
                            ),
                        ),
                        (ambiguous[mark],),
                    )
                )
            fields["number.decimal"] = decimal
            evidence["number.decimal"] = self.shown
        self.decimal = decimal

    def mixed_decimal(self, numbers: list[int], texts: list[int], clocks: list[int]) -> None:
        other = "," if self.decimal == "." else "."
        sets: dict[str, Any] = {"number.decimal": other}
        for p in texts:
            fitting = clocks_for(p, clocks)
            if len(fitting) == 1 and all(is_number(t, other) for _, t in self.filled[p]):
                sets[f"columns.{p}"] = {"role": "value", "time_column": fitting[0]}
        for p in numbers:
            if not all(is_number(t, other) for _, t in self.filled[p]):
                sets[f"columns.{p}"] = {"role": "unread", "reason": "text"}
        drafted = Option(
            self.decimal, f"Decimal {self.decimal!r}", {"number.decimal": self.decimal}
        )
        options = [drafted, Option(other, f"Decimal {other!r}", sets)]
        for mark in self.ambiguous:
            separator = "." if mark == "," else ","
            options.append(
                Option(
                    f"group_{mark}",
                    f"Decimal {separator!r}, thousands {mark!r}",
                    {"number.decimal": separator, "number.grouping": True},
                )
            )
        self.questions.append(
            Question("", "decimal", (), tuple(options), tuple(self.ambiguous.values()) + self.shown)
        )
