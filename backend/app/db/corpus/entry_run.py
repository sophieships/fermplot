"""Build a corpus run from its manifest entry, and check an existing run against one."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.run_status import RunStatus
from app.db.bulk import insert_models_in_batches
from app.db.corpus.organisms import corpus_organism
from app.kernel.refusals import CodedError
from app.models.domain import (
    DataSource,
    MeasurementChannel,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Workspace,
)
from app.models.run_events import event_kind_aliases, event_kind_from_label, event_kind_rule_origin
from app.schemas.gas_specs import CompositionGas, GasConstant, InletLineSpec, OutletSpec
from app.schemas.run_gas import RunGasSourceDeclare
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.schemas.scientific_specs import SpecInput
from app.services.audit_context import AuditContext
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_gas_sources import declare_gas_source
from app.services.run_volume_sources import record_volume_source

# A run shared by two corpora (preview, then full) differs in these and is the same run.
_CORPUS_SCOPED_FIELDS = frozenset(
    {
        "manifest_schema_version",
        "corpus_name",
        "corpus_fingerprint",
        "entry_fingerprint",
        "expected_run_count",
        "campaign",
        "generator_revision",
        "csv_path",
        "truth_path",
        "expected_measurement_count",
    }
)


class CorpusEntryChangedError(CodedError, RuntimeError):
    """Raised when a run to adopt was loaded from an entry whose run fields differ."""

    code = "corpus_entry_changed"

    def __init__(self, corpus_run_key: str, fields: list[str]) -> None:
        super().__init__(
            f"changed {', '.join(fields)} under corpus key {corpus_run_key}",
            context={"corpus_run_key": corpus_run_key, "fields": fields},
        )


def _run_metadata(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "synthetic": True,
        "manifest_schema_version": entry.get("manifest_schema_version"),
        "corpus_name": entry.get("corpus_name"),
        "corpus_run_key": entry.get("corpus_run_key"),
        "corpus_fingerprint": entry.get("corpus_fingerprint"),
        "entry_fingerprint": entry.get("entry_fingerprint"),
        "expected_run_count": entry.get("expected_run_count"),
        "csv_sha256": entry.get("csv_sha256"),
        "truth_sha256": entry.get("truth_sha256"),
        "campaign": entry.get("campaign"),
        "generator_revision": entry.get("generator_revision"),
        "program": entry.get("program"),
        "site": entry.get("site"),
        "scale_l": entry.get("scale_l"),
        "product": entry.get("product"),
        "model_key": entry.get("model_key"),
        "operation_mode": entry.get("operation_mode"),
        "anomaly_profile": entry.get("anomaly_profile"),
        "seed": entry.get("seed"),
        "tags": entry.get("tags", []),
        "expected_demo_tags": entry.get("expected_demo_tags", []),
    }


def _operation_mode_origin(mode: str) -> dict[str, str]:
    return {"kind": "source", "source": "corpus_manifest", "source_label": mode}


def build_corpus_run(entry: dict[str, Any], timezone_name: str, workspace: Workspace) -> Run:
    """Build a corpus run from its manifest entry."""
    organism_code, strain = corpus_organism(entry)
    operation_mode = entry.get("operation_mode")
    return Run(
        id=uuid4(),
        workspace_id=workspace.id,
        name=entry["run_name"],
        description=f"Synthetic {entry['organism']} process for {entry['product']}",
        status=RunStatus.DRAFT,
        timezone=timezone_name,
        organism_code=organism_code,
        strain=strain,
        run_metadata=_run_metadata(entry),
        operation_mode=operation_mode,
        operation_mode_origin=_operation_mode_origin(operation_mode) if operation_mode else None,
    )


def validate_adopted_run(db: Session, run: Run, entry: dict[str, Any]) -> DataSource | None:
    """Refuse a run whose sources or run fields differ from its entry; return its assays."""
    key = entry["corpus_run_key"]
    metadata = run.run_metadata or {}
    if metadata.get("csv_sha256") != entry["csv_sha256"]:
        raise RuntimeError(f"changed CSV checksum under corpus key {key}")
    if metadata.get("truth_sha256") != entry.get("truth_sha256"):
        raise RuntimeError(f"changed truth checksum under corpus key {key}")
    sources: dict[str, list[DataSource]] = {}
    for source in db.query(DataSource).filter(DataSource.run_id == run.id):
        sources.setdefault(source.source_kind, []).append(source)
    time_series = sources.pop("timeseries", [])
    assays = sources.pop("assay", [])
    if (
        [source.checksum for source in time_series] != [entry["csv_sha256"]]
        or sources
        or len(assays) > 1
    ):
        raise RuntimeError(f"run/source checksum conflict under corpus key {key}")
    loaded_entry = (time_series[0].source_metadata or {}).get("manifest") or {}
    changed = [
        name
        for name, value in entry.items()
        if name not in _CORPUS_SCOPED_FIELDS and loaded_entry.get(name) != value
    ]
    if changed:
        raise CorpusEntryChangedError(key, changed)
    return assays[0] if assays else None


def record_adopted_operation_mode(db: Session, run: Run, entry: dict[str, Any]) -> None:
    """Publish the manifest mode if the run has no recorded mode or origin."""
    if run.operation_mode is not None or run.operation_mode_origin is not None:
        return
    mode = entry["operation_mode"]
    changed = db.scalar(
        update(Run)
        .where(Run.id == run.id, Run.operation_mode.is_(None), Run.operation_mode_origin.is_(None))
        .values(operation_mode=mode, operation_mode_origin=_operation_mode_origin(mode))
        .returning(Run.id)
    )
    if changed is not None:
        bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])


def declare_corpus_volume(db: Session, run: Run, audit: AuditContext) -> None:
    """Declare the ungassed vessel volume channel written by corpus ingestion."""
    metric_id = db.scalar(
        select(MeasurementType.id)
        .join(MeasurementChannel, MeasurementChannel.measurement_type_id == MeasurementType.id)
        .where(MeasurementChannel.run_id == run.id, MeasurementType.code == "vessel_volume")
        .limit(1)
    )
    if metric_id is None:
        raise ValueError(f"Run {run.name!r} has no ingested vessel volume channel")
    declaration = RunVolumeSourceDeclare(
        source="measured", metric_id=metric_id, reading="ungassed_volume"
    )
    record_volume_source(db, run, declaration, audit)


_GAS_METRIC_CODES = frozenset({"airflow_lpm", "inlet_o2_percent", "o2_percent", "co2_percent"})


def validate_corpus_gas_units(db: Session) -> None:
    """Require canonical units on the metrics used by corpus gas declarations."""
    configured = db.scalars(
        select(MeasurementType.code).where(
            MeasurementType.code.in_(_GAS_METRIC_CODES),
            MeasurementType.default_unit_id.is_not(None),
        )
    )
    if missing := _GAS_METRIC_CODES.difference(configured):
        raise ValueError(
            f"Corpus gas metrics lack canonical units: {', '.join(sorted(missing))}. "
            "Apply the canonical unit plans first (python -m app.db.adopt_canonical_units)."
        )


def declare_corpus_gas(db: Session, run: Run, inlet_co2: float, audit: AuditContext) -> None:
    """Declare the gas composition inputs of a generated corpus run."""
    metrics = {
        code: SpecInput(metric_id=metric_id, source_kind="measurements")
        for code, metric_id in db.execute(
            select(MeasurementType.code, MeasurementType.id).where(
                MeasurementType.code.in_(_GAS_METRIC_CODES)
            )
        )
    }
    gas = CompositionGas(
        form="composition",
        lines={
            "inlet": InletLineSpec(
                flow=metrics["airflow_lpm"],
                flow_basis="dry",
                fraction_basis="dry",
                oxygen=metrics["inlet_o2_percent"],
                carbon_dioxide=GasConstant(constant=inlet_co2),
                inert=None,
                water=None,
            )
        },
        outlet=OutletSpec(
            fraction_basis="dry",
            oxygen=metrics["o2_percent"],
            carbon_dioxide=metrics["co2_percent"],
            flow=None,
            inert=None,
            water=None,
        ),
    )
    declare_gas_source(db, run, RunGasSourceDeclare(gas=gas), audit)


def create_events_and_phases(
    db: Session,
    run: Run,
    entry: dict[str, Any],
    timezone_name: str,
    run_start: datetime,
    actor: str,
) -> None:
    """Store the source events with their classifications and the recorded phases."""
    source_events = entry.get("events", [])
    aliases = event_kind_aliases(db.connection()) if source_events else {}
    events = []
    for event in source_events:
        label = event["event_type"]
        time_h = event.get("time_hours")
        events.append(
            RunEvent(
                id=uuid4(),
                run_id=run.id,
                event_type=label,
                event_kind=event_kind_from_label(label, aliases),
                kind_origin=event_kind_rule_origin(label),
                event_ts_utc=run_start + timedelta(hours=float(time_h))
                if time_h is not None
                else None,
                time_source="synthetic",
                timezone=timezone_name,
                description=event.get("description"),
                event_metadata={"synthetic": True},
                created_by=actor,
            )
        )

    phases = []
    for phase in entry.get("phases", []):
        start_h = phase.get("start_time_hours")
        end_h = phase.get("end_time_hours")
        phases.append(
            ProcessPhase(
                id=uuid4(),
                run_id=run.id,
                phase_type=phase["phase_type"],
                start_time_hours=start_h,
                end_time_hours=end_h,
                start_ts_utc=run_start + timedelta(hours=float(start_h))
                if start_h is not None
                else None,
                end_ts_utc=run_start + timedelta(hours=float(end_h)) if end_h is not None else None,
                description=f"Synthetic {phase['phase_type']} phase",
                phase_metadata={"synthetic": True},
            )
        )
    insert_models_in_batches(db, events)
    insert_models_in_batches(db, phases)
