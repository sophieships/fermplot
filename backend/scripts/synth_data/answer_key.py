"""The answer key of a rendered file: for each run it holds, the profile that reads it back."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.core.layout_profile.blocks import Blocks
from app.core.layout_profile.columns import Column
from app.core.layout_profile.grammar import (
    DelimitedContainer,
    Header,
    LayoutProfile,
    NumberFormat,
    Series,
    Units,
    WorkbookContainer,
)
from scripts.synth_data.run_table import RunTable


@dataclass(frozen=True)
class Answer:
    """The answer profile for one run of a rendered file.

    Attributes:
        run: The run the profile reads.
        profile: The grammar 1 profile that reads it.
        timezone: The upload zone that places the file's naive timestamps.
    """

    run: RunTable
    profile: LayoutProfile
    timezone: str | None


def answer_profile(
    container: DelimitedContainer | WorkbookContainer,
    find: Sequence[str],
    columns: Sequence[Column],
    *,
    units: Units = "in_header",
    decimal: str = ".",
    long: bool = False,
    select: str | None = None,
    blocks: Blocks | None = None,
) -> LayoutProfile:
    """Return the timeseries profile of a file's container, header and column roles."""
    return LayoutProfile(
        grammar_version=1,
        container=container,
        header=Header(find=tuple(find)),
        units=units,
        number=NumberFormat.model_validate({"decimal": decimal}),
        columns=tuple(columns),
        shape="long" if long else "wide",
        series=None if select is None else Series(select=select),
        blocks=blocks,
        target="timeseries",
    )
