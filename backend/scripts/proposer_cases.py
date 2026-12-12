"""Private answer keys and held-out files for the offline intake evaluation."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, NonNegativeInt, PositiveInt

from app.core.digests import sha256_hex
from app.core.layout_profile import Known, LayoutProfile, execute, fingerprint_layout
from scripts.synth_data.layouts import Layout, answers, files, render
from scripts.synth_data.run_table import RunTable, read_corpus
from tests.layout_profile_fixtures import HOURS, STRESS_ANSWERS, profile, stress_bytes, value
from tests.synth_layout_fixtures import (
    KEYS,
    PREVIEW_DIR,
    expected_channels,
    filename,
    renamed,
    twin_files,
)


@dataclass(frozen=True)
class Case:
    file: str
    vessel: int
    group: str
    data: bytes
    layout: LayoutProfile | None
    timezone: str | None = "UTC"
    held_out: bytes | None = None
    meanings: dict[str, str] | None = None
    units: dict[str, str | None] | None = None
    unread: list[int] | None = None
    previous: Known[str] | None = None
    corrections: int | None = None
    seconds: float | None = None


def generated(runs: list[RunTable], layout: Layout) -> Iterator[Case]:
    for number, held in enumerate(files(runs, layout), 1):
        data, second = twin_files(held, layout)
        name = f"{list(Layout).index(layout) + 1:02}-{number:02}{Path(filename(layout)).suffix}"
        for vessel, key in enumerate(answers(held, layout), 1):
            channels = list(expected_channels(key.run, KEYS[layout], vessel))
            yield Case(
                name,
                vessel,
                layout.value,
                data,
                key.profile,
                key.timezone,
                second,
                meanings={label: meaning for label, _, meaning, _ in channels},
                units={label: unit for label, unit, _, _ in channels},
                unread=[],
            )


def examples() -> Iterator[Case]:
    for number, (name, profiles) in enumerate(STRESS_ANSWERS.items(), 1):
        for vessel, expected in enumerate(profiles or (None,), 1):
            yield Case(
                f"stress-{number:02}.csv",
                vessel,
                name,
                stress_bytes(name),
                expected,
                unread=[] if expected else None,
            )
    yield Case("text.csv", 1, "unsupported", b"no table\x00", None)
    yield Case(
        "rows.csv",
        1,
        "unread rows",
        b"Event,Time (h),Mass (g)\nA,0,3\nFeed,,2\nB,1,4\n",
        profile(
            ["Event", "Time (h)", "Mass (g)"],
            [{"role": "unread", "reason": "text"}, HOURS, value(1)],
            unread_rows={"column": 0, "texts": ["Feed"]},
        ),
        unread=[3],
    )
    runs = read_corpus(PREVIEW_DIR)
    for layout in Layout:
        yield from generated(runs, layout)
    held = files(runs, Layout.TIDY)[0]
    first = answers(held, Layout.TIDY)[0]
    result = execute(render(held, Layout.TIDY), first.profile, timezone=first.timezone)
    previous = Known(
        "prior", first.profile, fingerprint_layout(result["metadata"]["layout_signature"])
    )
    changed = [renamed(run) for run in held]
    data, second = twin_files(changed, Layout.TIDY)
    yield Case(
        "revision.csv",
        1,
        "partial match",
        data,
        answers(changed, Layout.TIDY)[0].profile,
        held_out=second,
        unread=[],
        previous=previous,
    )


class Pilot(BaseModel, extra="forbid"):
    source: str
    software: str
    version: str
    sharing_terms: str | None = None
    previous: Known[str] | None = None
    file: str
    vessel: PositiveInt
    layout: LayoutProfile | None
    timezone: str | None = None
    held_out: str | None = None
    meanings: dict[str, str] | None = None
    units: dict[str, str | None] | None = None
    unread: list[PositiveInt] | None = None
    corrections: NonNegativeInt | None = None
    proposed_at: AwareDatetime | None = None
    approved_at: AwareDatetime | None = None


def pilot_cases(ledger: Path) -> list[Case]:
    """Keep each file in one source/software/version group and one side of the split."""
    assigned: dict[str, tuple[str, str]] = {}
    cases = []
    for line in ledger.read_bytes().splitlines():
        entry = Pilot.model_validate_json(line)
        group = " / ".join((entry.source, entry.software, entry.version))
        data = (ledger.parent / entry.file).read_bytes()
        second = (
            (ledger.parent / entry.held_out).read_bytes() if entry.held_out is not None else None
        )
        for role, content in (("example", data), ("held-out", second)):
            if content is not None:
                slot = group, role
                if assigned.setdefault(sha256_hex(content), slot) != slot:
                    raise ValueError(
                        f"{entry.file} reuses bytes across groups or the held-out split"
                    )
        seconds = None
        if entry.approved_at is not None:
            if entry.proposed_at is None or entry.approved_at < entry.proposed_at:
                raise ValueError(f"{entry.file} needs a proposal time before approval")
            seconds = (entry.approved_at - entry.proposed_at).total_seconds()
        cases.append(
            Case(
                Path(entry.file).name,
                entry.vessel,
                group,
                data,
                entry.layout,
                entry.timezone,
                second,
                entry.meanings,
                entry.units,
                entry.unread,
                previous=entry.previous,
                corrections=entry.corrections,
                seconds=seconds,
            )
        )
    return cases
