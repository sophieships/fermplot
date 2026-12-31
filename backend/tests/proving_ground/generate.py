"""Simulate first, then apply file-specific faults without changing the process."""

import csv
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from pydantic import AwareDatetime, Field

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.core import reporting_grid_rows
from scripts.synth_data.organisms.registry import get_simulator
from scripts.synth_data.run_table import split_unit
from tests.proving_ground.manifest import CEDEX, Lab, Model, Omission, Source, Target, load

START = datetime(2025, 3, 17, 8, tzinfo=UTC)
type Row = dict[str, float]


@dataclass
class Run:
    trajectory: list[Row]
    samples: list[Row]
    events: list[tuple[float, str]]


class Point(Model, frozen=True):
    row: int
    column: int
    vessel: str
    metric: str
    unit: str | None
    value: float | None
    time: float | str | None
    sample: str | None = None
    replicate: bool = False
    sheet: str | None = None
    code: str | None = None


class Answer(Target):
    vessel: str
    value: float


class Truth(Model):
    questions: list[str] = Field(default_factory=list)
    pending: set[str] = Field(default_factory=set, exclude=True)
    start: AwareDatetime | None = None
    starts: dict[str, AwareDatetime] = Field(default_factory=dict)
    defer: dict[str, set[int]] = Field(default_factory=dict)
    withdrawn: set[str] = Field(default_factory=set)
    private_inputs: bool = False
    answers: list[Answer]
    left_out: list[Omission]
    readings: dict[str, list[Point]]
    draws: dict[str, float] = Field(default_factory=dict)


def simulate(lab: Lab, offset: int, scale: float) -> Run:
    if lab.model in {"corynebacterium", "streptomyces", "chemostat"}:
        from tests.proving_ground.microbial import simulate_tank

        return simulate_tank(lab, scale, lab.seed + offset)
    recipe = RunRecipe(
        model_key=lab.model,
        seed=lab.seed + offset,
        scale_l=scale,
        duration_h=lab.duration_h,
        dt_h=0.25,
        operation_mode="batch" if lab.feed_start_h is None else "fed_batch",
        feed_start_h=lab.feed_start_h or lab.duration_h + 24,
    )
    result = get_simulator(lab.model)(recipe)
    if any(source.style for source in lab.files.values()):
        from tests.proving_ground.microbial import check_balance

        check_balance(result.balance)
        if lab.model == "bacillus_secreted":
            for row in result.rows:
                row["pH.SP"] = result.planned_conditions["ph_setpoint"]
    by_hour = {row["Time (h)"]: row for row in result.rows}
    trajectory = reporting_grid_rows(result.rows, recipe.dt_h)
    if trajectory[-1] != result.rows[-1]:
        trajectory.append(result.rows[-1])
    samples = [by_hour[h] for h in result.sample_times_h]
    events = [(event.time_hours, event.description) for event in result.events]
    return Run(trajectory, samples, events)


def _workbook(path, rows, percent, merged, title="Results"):
    book = Workbook()
    sheet = book.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    if merged:
        sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=sheet.max_column)
    for row, col in percent:
        cell = sheet.cell(row, col)
        cell.value /= 100
        cell.number_format = "0.000%"
    for col in sheet.columns:
        sheet.column_dimensions[get_column_letter(col[0].column)].width = 26

    # Excel package timestamps otherwise change on every save, including the XML inside.
    buffer = BytesIO()
    book.properties.created = START.replace(tzinfo=None)
    book.save(buffer)
    with ZipFile(buffer) as raw, ZipFile(path, "w") as output:
        for name in sorted(raw.namelist()):
            data = raw.read(name)
            if name == "docProps/core.xml":
                data = re.sub(
                    b"(<dcterms:modified[^>]*>)[^<]*", rb"\g<1>2025-03-17T08:00:00Z", data
                )
            output.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)


def _table(path: Path, source: Source, runs: dict[str, Run], omitted: list[Omission], start):
    faults = source.faults
    elapsed = "elapsed_hours" in faults
    flipped = "transposed" in faults
    workbook = source.kind == "offline"
    sampled = source.kind != "controller"
    columns = ["Time (h)" if elapsed else "Timestamp"]
    if "several_vessels" in faults:
        columns.append("Vessel")
    if sampled:
        columns.append("Sample ID")
    first = len(columns) + 1
    columns.extend(source.reported)
    header = list(columns)
    rows = []
    if "merged_header" in faults:
        rows.append(["Fermentation group — sample results"])
    if "units_row" in faults:
        header = [split_unit(c)[0] for c in columns]
    rows.append(header)
    if "units_row" in faults:
        rows.append([split_unit(c)[1] for c in columns])
    points = []
    percent = []
    sheet = "Results!" if workbook else ""

    def position(row, col):
        return (col, row) if flipped else (row, col)

    def skip(reason, col=None):
        row = len(rows) + 1
        at = get_column_letter(row) if flipped else str(row)
        if col is not None:
            r, c = position(row, col)
            at = f"{get_column_letter(c)}{r}"
        omitted.append(Omission(file=path.name, at=sheet + at, reason=reason))

    for vessel, run in runs.items():
        for index, reading in enumerate(run.samples if sampled else run.trajectory):
            if vessel == next(iter(runs)) and index == 8 and "repeated_header" in faults:
                skip("repeated header")
                rows.append(header)
            hour = reading["Time (h)"]
            when = start + timedelta(hours=hour)
            stamp = (
                when.strftime("%d/%m/%Y %H:%M:%S") if "day_first" in faults else when.isoformat()
            )
            missing = vessel == next(iter(runs)) and index == 3 and "missing_time" in faults
            cells = [hour if elapsed else stamp]
            if missing:
                skip("missing time")
                cells[0] = None
            if "several_vessels" in faults:
                cells.append(vessel)
            code = f"{vessel}-S{index + 1:02}" if sampled else None
            if sampled:
                cells.append(code)
            for col, name in enumerate(source.columns, first):
                metric, unit = split_unit(columns[col - 1])
                value = round(reading[name], 3)
                if name in source.report_mg_l:
                    value = round(value * 1000)
                r, c = position(len(rows) + 1, col)
                if (
                    vessel == next(iter(runs))
                    and index == 1
                    and col == first
                    and "comment" in faults
                ):
                    skip("comment", col)
                    cells.append(f"{value} ? rerun")
                    continue
                if "percent_cells" in faults and unit == "%":
                    percent.append((r, c))
                cells.append(value)
                if not missing:
                    points.append(
                        Point(
                            row=r,
                            column=c,
                            vessel=vessel,
                            metric=metric,
                            unit=unit,
                            value=value,
                            time=hour if elapsed else when.isoformat(),
                            sample=code,
                        )
                    )
            if "decimal_comma" in faults:
                cells = [str(v).replace(".", ",") if isinstance(v, float) else v for v in cells]
            rows.append(cells)
            if vessel == next(iter(runs)) and index == 2 and "duplicate_sample" in faults:
                skip("duplicate sample")
                rows.append(cells)
    if workbook:
        _workbook(
            path, zip(*rows, strict=True) if flipped else rows, percent, "merged_header" in faults
        )
    else:
        with path.open("w", newline="") as handle:
            delimiter = ";" if "decimal_comma" in faults or source.kind == "controller" else ","
            csv.writer(handle, delimiter=delimiter).writerows(rows)
    return points


def _cedex(path: Path, run: Run, vessel, start) -> list[Point]:
    points = []
    end = start + timedelta(hours=run.samples[-1]["Time (h)"], minutes=25)
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t")
        writer.writerow(
            [
                "0",
                end.isoformat(),
                "#ARC-FILE#",
                "1.1a",
                start.date(),
                end.date(),
                "CEDEX BIO HT",
                "C2",
                "7.0.0.2410 (2410)",
                "Operator",
            ]
        )
        for i, row in enumerate(run.samples, 1):
            code = f"{vessel}-S{i:02}"
            measured = start + timedelta(hours=row["Time (h)"], minutes=25)
            for key, metric in CEDEX.items():
                value = round(row[f"{metric} (g/L)"], 3)
                writer.writerow(
                    [
                        "40",
                        measured.isoformat(),
                        code,
                        vessel,
                        "SAM",
                        "",
                        key,
                        "1/1",
                        "g/L",
                        "",
                        value,
                        "0",
                        "R",
                    ]
                )
                points.append(
                    Point(
                        row=len(points) + 2,
                        column=11,
                        vessel=vessel,
                        sample=code,
                        metric=metric,
                        unit="g/L",
                        time=measured.isoformat(),
                        value=value,
                    )
                )
    return points


def canonical(point: Point, source: Source):
    if f"{point.metric} (g/L)" in source.report_mg_l:
        assert point.value is not None
        return "g/L", point.value / 1000
    return point.unit, point.value


def generate(folder: Path, destination: Path) -> Truth:
    lab = load(folder)
    scales = (
        lab.scale_l
        if isinstance(lab.scale_l, dict)
        else {f"V{i + 1:02}": lab.scale_l for i in range(lab.vessels)}
    )
    runs = {v: simulate(lab, i, scale) for i, (v, scale) in enumerate(scales.items())}
    start = lab.start or START
    files = destination / "files"
    files.mkdir(parents=True, exist_ok=True)
    answers = [
        Answer(
            **target.model_dump(),
            vessel=vessel,
            value=next(
                row
                for row in run.trajectory
                if row["Time (h)"] == (target.time if target.time is not None else lab.duration_h)
            )[target.column],
        )
        for vessel, run in runs.items()
        for target in lab.answers
        if target.method == "harvest"
    ]
    omitted = []
    readings = {}
    for name, source in lab.files.items():
        selected = {source.vessel: runs[source.vessel]} if source.vessel else runs
        path = files / name
        if source.style:
            from tests.proving_ground.writers_microbial import write

            readings[name] = write(path, source, runs, omitted)
        elif source.kind == "notes":
            path.write_text(
                "".join(
                    f"{vessel} +{hour:g} h  {event}\n"
                    for vessel, run in runs.items()
                    for hour, event in run.events
                )
            )
        elif source.kind == "cedex":
            readings[name] = _cedex(
                path, next(iter(selected.values())), next(iter(selected)), start
            )
        else:
            readings[name] = _table(path, source, selected, omitted, start)
    for answer in answers:
        if not any(
            point.metric == answer.metric
            and point.vessel == answer.vessel
            and canonical(point, lab.files[file]) == (answer.unit, round(answer.value, 3))
            for file, points in readings.items()
            for point in points
        ):
            raise ValueError(f"No reading for {answer.vessel} {answer.metric} at harvest")
        if abs(round(answer.value, 3) - answer.value) > answer.tolerance:
            raise ValueError(f"Tolerance below instrument precision for {answer.metric}")
    for target in lab.answers:
        if target.method != "harvest":
            from tests.proving_ground.microbial import sample_answer

            for vessel, run in runs.items():
                answers.append(sample_answer(target, vessel, run.samples, readings))
    if set(omitted) != set(lab.left_out) or len(omitted) != len(lab.left_out):
        raise ValueError(f"Check left_out against the generated omissions: {omitted}")
    draws = {
        f"{vessel}-S{i:02}": row["Time (h)"]
        for vessel, run in runs.items()
        for i, row in enumerate(run.samples, 1)
    }
    truth = Truth(start=start, answers=answers, left_out=omitted, readings=readings, draws=draws)
    (destination / "lab.toml").write_bytes((folder / "lab.toml").read_bytes())
    (destination / "truth.json").write_text(truth.model_dump_json(indent=2))
    (destination / "process.json").write_text(
        json.dumps({v: vars(run) for v, run in runs.items()}, allow_nan=False, sort_keys=True)
    )
    return truth
