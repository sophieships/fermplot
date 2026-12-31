"""Matching the text of a workbook header across a row or down a column."""

GROUP_SEPARATOR = " / "


def combine(group: str, name: str) -> str:
    """Return the header text of a group label over a name: both joined, or the one present."""
    return f"{group}{GROUP_SEPARATOR}{name}" if group and name else group or name


def fallbacks(find: tuple[str, ...]) -> list[int]:
    table, matched = [0] * len(find), 0
    for index in range(1, len(find)):
        while matched and find[index] != find[matched]:
            matched = table[matched - 1]
        matched += find[index] == find[matched]
        table[index] = matched
    return table


def span(cells: list[str], find: tuple[str, ...], fallbacks: list[int]) -> int | None:
    """Return where ``find`` first starts in ``cells``.

    One Knuth-Morris-Pratt pass, so a long header with a repeated prefix costs a row's
    length, not its length times the header's.
    """
    matched = 0
    for index, cell in enumerate(cells):
        while matched and cell != find[matched]:
            matched = fallbacks[matched - 1]
        matched += cell == find[matched]
        if matched == len(find):
            return index - matched + 1
    return None
