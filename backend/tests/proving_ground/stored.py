"""Compare completed generations with the lab, including what scientific reads withhold."""

import re
from collections import Counter, defaultdict
from datetime import datetime
from math import isclose, isfinite

from pydantic import Field
from sqlalchemy import select

from app.core.csv_processor import CSVProcessor
from app.core.digests import sha256_hex
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    AssayResult,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Run,
    Sample,
    Unit,
    UploadedFile,
    Workspace,
)
from app.models.source_file_splits import SourceFileSplitSeries
from app.services.channel_fetch import EPOCH, NO_INSTANT, fetch_stored_channels
from app.services.channel_series import point_reasons
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import run_assay_ineligibility_reason
from app.services.unit_conversion import conversion_coefficients, units_share_dimension
from app.services.unit_resolution import load_unit_resolver
from scripts.synth_data.run_table import split_unit
from tests.proving_ground.evidence import layout_accounting, missing_markers
from tests.proving_ground.generate import START, Point, canonical
from tests.proving_ground.imports import Check
from tests.proving_ground.packages_io import file_path, package, read_key
from tests.proving_ground.reported import reported, source_rows


class Stored(Check):
    friction: list[str] = Field(default_factory=list)
    withheld: dict[str, int] = Field(default_factory=dict)
    runs: dict[str, str] = Field(default_factory=dict)
    problems: list[str] = Field(default_factory=list)
    unread: list[str] = Field(default_factory=list)
    reported: dict[str, str] = Field(default_factory=dict)
    lost_samples: list[str] = Field(default_factory=list)
    selected: list[Point] = Field(default_factory=list)


def _value(value, check):
    if value is None or not isfinite(value):
        check.withheld["unavailable"] = check.withheld.get("unavailable", 0) + 1
        return None
    return float(value)


def _channels(
    rows, vessel, labels, fingerprints, check, source, absolute, start, samples, across, gaps
):
    # Plain CSV numbers data records. Profiled tables number the whole sheet.
    offset = 2 if source.parser_version == CSVProcessor.parser_version else 1
    for stored in rows:
        channel = stored.channel
        reasons = point_reasons(stored, fingerprints)
        for i, row in enumerate(stored.row_index):
            if (int(row) + offset, channel.column_name) in gaps and not isfinite(stored.value[i]):
                continue
            if reason := reasons[i]:
                check.withheld[reason] = check.withheld.get(reason, 0) + 1
            elif CHANNEL_QUALITY_CODES[stored.quality[i]] not in DEFAULT_QUALITY_FILTER:
                check.withheld["quality"] = check.withheld.get("quality", 0) + 1
            if absolute and (
                channel.time_source == "projected" or stored.instants[i] == NO_INSTANT
            ):
                check.problems.append(f"Missing timestamp at row {row + offset}")
            elif channel.time_source != "projected" and stored.instants[i] != NO_INSTANT:
                micros = (start - EPOCH).total_seconds() * 1e6 + stored.time_hours[i] * 3.6e9
                if abs(micros - stored.instants[i]) > 1:
                    check.problems.append(f"Timestamp mismatch at row {row + offset}")
            yield Point(
                row=across.get(channel.acquisition_source_segment_id, int(row) + offset),
                sample=samples.get(str(row)),
                column=0,
                vessel=vessel,
                metric=labels.get(stored.metric_code, stored.metric_code),
                unit=stored.unit,
                value=_value(stored.value[i], check),
                time=float(stored.time_hours[i]),
            )


def _assays(db, job, vessel, labels, fingerprints, check, source, clocks, unused):
    reason = run_assay_ineligibility_reason(
        AssayResult, MeasurementType, unit_fingerprints=fingerprints
    )
    query = (
        select(AssayResult, Sample, MeasurementType.code, Unit.symbol, reason)
        .join(Sample, Sample.id == AssayResult.sample_id)
        .join(MeasurementType, MeasurementType.id == AssayResult.measurement_type_id)
        .outerjoin(Unit, Unit.id == AssayResult.canonical_unit_id)
        .where(AssayResult.ingestion_job_id == job.id)
    )
    for result, sample, code, unit, excluded in db.execute(query):
        unused.pop(result.id, None)
        if (
            result.data_source_id != source.id
            or result.run_id != source.run_id
            or sample.run_id != source.run_id
        ):
            check.problems.append(f"Wrong run for {sample.sample_code}")
        row = result.result_metadata["source_row_number"]
        if row in clocks:
            measured = result.result_metadata.get("measured_at")
            instant = datetime.fromisoformat(measured) if measured else sample.sample_ts_utc
            if instant != clocks[row]:
                check.problems.append(f"Timestamp mismatch at row {row}")
        if sample.sample_time_hours is None:
            excluded = "missing_draw_time"
        elif result.quality not in DEFAULT_QUALITY_FILTER:
            excluded = "quality"
        if excluded:
            check.withheld[excluded] = check.withheld.get(excluded, 0) + 1
        yield Point(
            row=row,
            column=0,
            vessel=vessel,
            metric=labels.get(code, code),
            sample=sample.sample_code,
            unit=unit,
            time=sample.sample_time_hours,
            value=_value(result.canonical_value_numeric, check),
        )


class Installation:
    """Express the independent key in the configured units before reading any observations."""

    def __init__(self, db, catalog):
        self.resolver = load_unit_resolver(db)
        defaults = dict(
            db.execute(select(MeasurementType.code, MeasurementType.default_unit_id)).all()
        )
        self.units = {
            label: self.resolver.by_id(defaults.get(m.code)) for label, m in catalog.items()
        }

    def convert(self, point):
        target = self.units.get(point.metric)
        if not target or point.unit == target.symbol or point.value is None:
            return point
        if point.unit is None and target.symbol == "pH":
            return point.model_copy(update={"unit": target.symbol})
        source = self.resolver.resolve(point.unit).unit
        if not source or not units_share_dimension(source, target):
            return point
        scale, offset = conversion_coefficients(source, target)
        change = dict(unit=target.symbol, value=float(point.value * scale + offset))
        if hasattr(point, "tolerance"):
            change["tolerance"] = float(point.tolerance * scale)
        return point.model_copy(update=change)


def _expected(point, source, draws, start, reported):
    unit, value = (point.unit, point.value) if reported else canonical(point, source)
    time = point.time
    if point.sample in draws:
        time = draws[point.sample]
    elif isinstance(time, str):
        time = (datetime.fromisoformat(time) - start).total_seconds() / 3600
    return point.model_copy(update=dict(time=time, unit=unit, value=value, column=0))


def _compare(check, expected, actual, unresolved, times):
    check.read = len(actual)
    missing, unexpected = [], []
    by_cell = defaultdict(list)
    for point in actual:
        by_cell[point.vessel, point.sheet, point.row, point.metric].append(point)
        if point.time in times:
            check.selected.append(point)
    lost = {p.sample for p in expected if p.sample} - {p.sample for p in actual}
    for want in expected:
        candidates = by_cell[want.vessel, want.sheet, want.row, want.metric]
        for got in candidates:
            if (
                got.unit == want.unit
                and got.sample in (None, want.sample)
                and (
                    (got.time is None and "missing_draw_time" in check.withheld)
                    or (
                        got.time is not None
                        and isclose(got.time, want.time, abs_tol=1e-10, rel_tol=0)
                    )
                )
                and (
                    got.value is None
                    or (
                        want.value is not None
                        and isclose(got.value, want.value, abs_tol=1e-12, rel_tol=1e-13)
                    )
                )
            ):
                if want.sample and not got.sample:
                    lost.add(want.sample)
                candidates.remove(got)
                break
        else:
            missing.append(want)
    for points in by_cell.values():
        # A sensor gap retained as a null is already counted as unavailable.
        unexpected.extend(p for p in points if p.value is not None)
    check.lost_samples = sorted(lost)
    check.missing, check.unexpected = len(missing), len(unexpected)
    check.first_missing, check.first_unexpected = (
        next(iter(missing), None),
        next(iter(unexpected), None),
    )
    if check.problems or unexpected:
        check.status = "silently wrong import"
    elif missing and all((p.vessel, p.sheet, p.metric) in unresolved for p in missing):
        check.status = "unresolved columns"
        check.unread_columns = sorted({p.metric for p in missing})
    elif missing:
        check.status = "silently wrong import"
    elif check.withheld:
        check.status = "withheld"
    elif lost:
        check.status = "lost sample IDs"


def _workspace_inventory(db, workspace):
    sources = dict(
        db.execute(
            select(DataSource.id, DataSource.source_name).where(
                DataSource.workspace_id == workspace
            )
        ).all()
    )
    channels = dict(
        db.execute(
            select(MeasurementChannel.id, MeasurementChannel.ingestion_job_id).where(
                MeasurementChannel.workspace_id == workspace
            )
        ).all()
    )
    assays = dict(
        db.execute(
            select(AssayResult.id, AssayResult.ingestion_job_id)
            .join(Run, Run.id == AssayResult.run_id)
            .where(Run.workspace_id == workspace)
        ).all()
    )
    return sources, channels, assays


def _duplicates(results, observed, repeats):
    for (vessel, metric, time), files in observed.items():
        if len(files) <= 1 + repeats[vessel, metric, time]:
            continue
        for file in set(files):
            check = results[file]
            check.status = "silently wrong import"
            check.problems.append(f"{len(files)} values for {vessel} {metric} at {time} h")


def stored(db, slug, folder, truth, installation=None):
    lab = package(folder)
    catalog = lab.catalog(truth)
    start = truth.start or lab.start or START
    times = {a.time if a.time is not None else lab.duration_h for a in truth.answers} or {
        lab.duration_h
    }
    times.update(
        op.time if op.time is not None else lab.duration_h
        for answer in truth.answers
        for op in answer.inputs
        if not isinstance(op, str)
    )
    installation = installation or Installation(db, catalog)
    workspace = db.scalars(select(Workspace.id).where(Workspace.slug == slug)).one()
    query = (
        select(
            DataSource, IngestionJob, SourceFileSplitSeries.series, Run.name, UploadedFile.filename
        )
        .outerjoin(UploadedFile, UploadedFile.id == DataSource.uploaded_file_id)
        .join(Run, Run.id == DataSource.run_id)
        .join(IngestionJob, IngestionJob.data_source_id == DataSource.id)
        .outerjoin(SourceFileSplitSeries, SourceFileSplitSeries.data_source_id == DataSource.id)
        .where(DataSource.workspace_id == workspace, IngestionJob.status != "superseded")
    )
    unclaimed, unused_channels, unused_assays = _workspace_inventory(db, workspace)
    populated = set(unused_channels.values()) | set(unused_assays.values())
    observed, repeats = defaultdict(list), Counter()
    sources, channels = defaultdict(list), defaultdict(list)
    runs = set()
    for source, job, series, name, filename in db.execute(query):
        sources[source.checksum].append((source, job, series, name, filename))
        runs.add(source.run_id)
    if not (folder / "lab.toml").exists():
        # A replacement that stopped at preview leaves the earlier export active.
        completed = {
            file
            for file in truth.readings
            if any(
                job.status == "completed"
                for _, job, *_ in sources.get(sha256_hex(file_path(folder, file).read_bytes()), ())
            )
        }
        truth = read_key(folder, completed=completed)
    fingerprints = unit_evidence_fingerprints(db)
    for row in fetch_stored_channels(db, workspace, run_ids=list(runs), include_source_value=False):
        channels[row.channel.ingestion_job_id].append(row)
    across = source_rows(db, unclaimed)
    results, by_vessel, by_run = {}, {}, {}
    for file, points in truth.readings.items():
        path = file_path(folder, file)
        instrument = lab.files[path.name]
        data = path.read_bytes()
        checksum = sha256_hex(data)
        matching = sources[checksum]
        # Two instruments may produce byte-identical exports for different vessels.
        names = {e[4] for e in matching if e[4] in lab.files}
        entries = [e[:4] for e in matching if e[4] not in names or e[4] == path.name]
        sources[checksum] = [e for e in matching if e[4] in names and e[4] != path.name]
        check = results[file] = Stored(status="read", expected=len(points))
        for source, *_ in entries:
            unclaimed.pop(source.id, None)
        if any(job.status == "completed" for _, job, _, _ in entries):
            kept = []
            for entry in entries:
                job = entry[1]
                if job.status in {"failed", "dead_letter"} and job.id not in populated:
                    check.friction.append(f"{file} imported after an empty failed attempt")
                else:
                    kept.append(entry)
            entries = kept
        statuses = {job.status for _, job, _, _ in entries}
        if not entries and (file in truth.pending or not points):
            check.status = "awaiting answer" if file in truth.pending else "superseded"
            continue
        if statuses != {"completed"}:
            check.status = ", ".join(sorted(statuses)) or "not imported"
            continue
        keyed_sheets = any(p.sheet is not None for p in points)
        actual, unresolved = [], set()
        for source, job, series, name in entries:
            unread, selected, sheet = layout_accounting(source, data)
            check.unread.extend(unread)
            if not keyed_sheets:
                sheet = None
            scoped = [p for p in points if p.sheet == sheet]
            clocks = {
                p.row: datetime.fromisoformat(p.time) for p in scoped if isinstance(p.time, str)
            }
            labels = {catalog[p.metric].code: p.metric for p in scoped if catalog[p.metric].code}
            vessels = {p.vessel for p in scoped}
            vessel = series or (selected.select if selected else instrument.vessel)
            if not vessel:
                vessel = next(iter(vessels)) if len(vessels) == 1 else name
            first = len(actual)
            run = str(source.run_id)
            if (
                by_vessel.setdefault(vessel, run) != run
                or by_run.setdefault(run, vessel) != vessel
                or (series and selected and series != selected.select)
                or (name in lab.names and name != vessel)
                or any(v != vessel for v in re.findall(r"\bV\d+\b", name))
            ):
                check.problems.append(f"Wrong run for {vessel} in {name}")
            check.runs[vessel] = run
            if source.source_kind == "assay":
                actual.extend(
                    _assays(
                        db, job, vessel, labels, fingerprints, check, source, clocks, unused_assays
                    )
                )
            else:
                parse = (job.step_details or {}).get("parse", {})
                samples = parse.get("sample_codes", {})
                gaps = missing_markers(parse, check)
                rows = channels[job.id]
                for r in rows:
                    unused_channels.pop(r.channel.id, None)
                if any(
                    r.channel.run_id != source.run_id or r.channel.data_source_id != source.id
                    for r in rows
                ):
                    check.problems.append(f"Channel in wrong run for {vessel}")
                actual.extend(
                    _channels(
                        rows,
                        vessel,
                        labels,
                        fingerprints,
                        check,
                        source,
                        bool(clocks),
                        truth.starts.get(vessel, start),
                        samples,
                        across,
                        gaps,
                    )
                )
                actual.extend(
                    reported(
                        db, job, source, check, vessel, samples, across, unused_channels, clocks
                    )
                )
                columns = db.scalars(
                    select(MetricMapping.column_name).where(
                        MetricMapping.data_source_id == source.id,
                        MetricMapping.measurement_type_id.is_(None),
                    )
                )
                unresolved.update(
                    (vessel, sheet, split_unit(c.split(" / ")[-1])[0]) for c in columns
                )
            if sheet:
                for i in range(first, len(actual)):
                    actual[i] = actual[i].model_copy(update={"sheet": sheet})
        expected = []
        for p in points:
            raw = p.metric in check.reported
            target = _expected(p, instrument, truth.draws, truth.starts.get(p.vessel, start), raw)
            expected.append(target if raw else installation.convert(target))
        for point in actual:
            if point.time is not None and point.value is not None:
                observed[
                    point.vessel,
                    catalog[point.metric].code or point.metric
                    if point.metric in catalog
                    else point.metric,
                    point.time,
                ].append(file)
        repeats.update(
            (p.vessel, catalog[p.metric].code or p.metric, p.time) for p in expected if p.replicate
        )
        _compare(check, expected, actual, unresolved, times)
    _duplicates(results, observed, repeats)
    if unclaimed or unused_channels or unused_assays:
        details = [f"Unclaimed source {name or key}" for key, name in unclaimed.items()]
        details.extend(f"Unclaimed channel {key}" for key in unused_channels)
        details.extend(f"Unclaimed assay {key}" for key in unused_assays)
        results["Workspace"] = Stored(status="silently wrong import", expected=0, problems=details)
    return results
