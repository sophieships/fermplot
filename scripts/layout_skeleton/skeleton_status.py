"""Identify status words that a skeleton keeps verbatim."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Sequence

from skeleton_layout import kind

MISSING_MARKERS = frozenset(
    {
        "",
        "na",
        "n/a",
        "nan",
        "-nan",
        "null",
        "none",
        "<na>",
        "#na",
        "#n/a",
        "#n/a n/a",
        "1.#ind",
        "-1.#ind",
        "1.#qnan",
        "-1.#qnan",
    }
)
NON_FINITE_MARKERS = frozenset({"inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"})


def infer_status_words(
    table: Sequence[Sequence[str]],
    data_start: int,
    cell_kind: Callable[[int, int], str] | None,
) -> dict[int, set[str]]:
    """Return repeated text tokens in columns where most filled cells are numeric or time values."""
    filled: Counter[int] = Counter()
    numeric: Counter[int] = Counter()
    words: dict[int, Counter[str]] = defaultdict(Counter)
    for row in range(data_start, len(table)):
        for column, token in enumerate(table[row]):
            category = kind(token) if cell_kind is None else cell_kind(row, column)
            if category == "empty" or (category == "text" and not token):
                continue
            filled[column] += 1
            if category in ("number", "time", "moment", "duration"):
                numeric[column] += 1
            elif category == "text":
                words[column][token] += 1
    return {
        column: {token for token, count in counts.items() if count >= 2 and kind(token) == "text"}
        for column, counts in words.items()
        if 2 * numeric[column] > filled[column]
    }
