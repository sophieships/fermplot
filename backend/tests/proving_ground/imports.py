"""Exercise reader output without giving the proposer a layout or simulated values."""

from collections import Counter
from pathlib import Path

from pydantic import Field

from app.core.cedex_bio_ht import CedexBioHtOptions, CedexBioHtReader
from app.core.layout_profile import (
    LayoutRefusal,
    answer,
    execute,
    propose,
    propose_workbook,
    read_samples,
    survey_workbook,
)
from app.kernel.refusals import CodedError
from scripts.synth_data.run_table import split_unit
from tests.proving_ground.generate import Point, Truth
from tests.proving_ground.manifest import CEDEX, Model, load


class Check(Model):
    status: str
    expected: int
    read: int = 0
    message: str = ""
    questions: list[str] = Field(default_factory=list)
    missing: int = 0
    unexpected: int = 0
    first_missing: Point | None = None
    first_unexpected: Point | None = None
    unread_columns: list[str] = Field(default_factory=list)


def compare(expected: list[Point], observed: list[Point]) -> Check:
    """Keep multiplicity so a duplicate cannot cancel a missing reading."""
    wanted, got = Counter(expected), Counter(observed)
    missing, extra = wanted - got, got - wanted
    return Check(
        status="silently wrong import" if missing or extra else "read",
        expected=len(expected),
        read=len(observed),
        missing=missing.total(),
        unexpected=extra.total(),
        first_missing=next(iter(missing), None),
        first_unexpected=next(iter(extra), None),
    )


def _analyzer(path, data):
    catalog = load(path.parent.parent).catalog()
    analytes = {key: catalog[label].code for key, label in CEDEX.items()}
    options = CedexBioHtOptions(reader="cedex_bio_ht", analytes=analytes)
    result = CedexBioHtReader.read(data, options.interpretation("UTC"))
    metrics = {code: CEDEX[key] for key, code in analytes.items()}
    return [
        Point(
            row=row.row_number,
            column=11,
            vessel="V01",
            sample=row.sample_code,
            unit=row.unit,
            metric=metrics[row.analyte],
            value=row.value,
            time=row.measured_at.isoformat() if row.measured_at else None,
        )
        for row in result.rows
    ]


def _read(data, profile):
    vessel = profile.series.select if profile.series else "V01"
    if profile.target == "samples":
        result = read_samples(data, profile, timezone="UTC")
        return [
            Point(
                row=r.row_number,
                column=profile.read_header().index(r.source_field) + 1,
                vessel=vessel,
                sample=r.sample_code,
                metric=split_unit(r.source_field)[0],
                unit=r.unit,
                value=r.value,
                time=r.sample_ts_utc.isoformat() if r.sample_ts_utc else r.sample_time_hours,
            )
            for r in result.rows
        ]
    read = execute(data, profile, timezone="UTC")
    if not read["success"]:
        raise LayoutRefusal(read["error_code"], read["error"], read.get("error_context", {}))
    points = []
    for row in read["raw_records"]:
        desc = row["channel_descriptor"]
        label = (desc["tag"] or desc["header"] or row["column_name"]).split(" / ")[-1]
        if desc["unit"]:
            label = label.removesuffix(f" [{desc['unit']}]")
        when = row["ts_utc"]
        points.append(
            Point(
                row=row["row_index"] + 1,
                column=row["column_position"] + 1,
                vessel=vessel,
                metric=split_unit(label)[0],
                unit=desc["unit"],
                value=row["value_numeric"],
                time=when.isoformat() if when else row["time_hours"],
            )
        )
    return points


def inspect_file(path: Path, expected: list[Point]) -> Check:
    data = path.read_bytes()
    questions = []
    try:
        if path.suffix == ".txt" and b"\t#ARC-FILE#\t" in data.partition(b"\n")[0]:
            return compare(expected, _analyzer(path, data))
        draft = (
            propose_workbook(data, survey_workbook(data)).proposal
            if path.suffix == ".xlsx"
            else propose(data)
        )
        questions = [
            f"{q.kind}: " + " / ".join(o.label for o in q.options[:2]) for q in draft.questions
        ]
        if not questions:
            profiles = [answer(draft, {})]
        elif len(questions) == 1 and draft.questions[0].kind == "series":
            question = draft.questions[0]
            profiles = [
                answer(draft, {question.id: o.id}) for o in question.options if o.sets.get("series")
            ]
            if not profiles:
                return Check(status="questions", expected=len(expected), questions=questions)
        else:
            return Check(status="questions", expected=len(expected), questions=questions)
        observed = [point for profile in profiles for point in _read(data, profile)]
    except CodedError as error:
        return Check(
            status="refused",
            expected=len(expected),
            questions=questions,
            message=f"{error.code}: {error}",
        )
    profile = profiles[0]
    # Timeseries retain the reading at its source coordinates but have no sample identity.
    if profile.target == "timeseries":
        expected = [p.model_copy(update={"sample": None}) for p in expected]
    check = compare(expected, observed)
    check.questions = questions
    check.unread_columns = [profile.read_header()[i] for i in profile.positions("unread")]
    return check


def inspect_lab(folder: Path, truth: Truth) -> dict[str, Check]:
    return {
        name: inspect_file(folder / "files" / name, expected)
        for name, expected in truth.readings.items()
    }
