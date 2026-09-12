"""Run frozen bytes through ingestion and retained scalar publication."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.corpus import loader
from app.db.corpus.fingerprint import entry_fingerprint, manifest_fingerprint_payload, sha256_json
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AcquisitionSourceSegment,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    ProcessPhase,
    RetainedStorageCapacity,
    Run,
    RunEvent,
    ScientificStorageBudget,
    Unit,
    UnitAlias,
    Workspace,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.catalogue_readiness import catalogue_snapshot
from tests.retained_execution_fixtures import prepare, publish
from tests.retained_replay import _chunk_records
from tests.scientific_regression.profile import BACKEND
from tests.scientific_regression.records import (
    CLASSIFICATION,
    ComparableRecord,
    Identities,
    digest,
    metric_science,
)

FIXED_CLOCK = datetime(2026, 1, 1, tzinfo=timezone.utc)
APPROVALS = {"product_concentration": "g/L", "temperature": "C", "do": "%"}


def fixture_setup(engine, root, case, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "false")
    root.mkdir()
    actor = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Scientific regression fixture",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    with Session(engine) as db:
        seed_development(db)
        units = {unit.symbol: unit for unit in db.scalars(select(Unit))}
        metrics = {metric.code: metric for metric in db.scalars(select(MeasurementType))}
        original = {}
        for code, symbol in APPROVALS.items():
            metric = metrics[code]
            original[code] = {
                "code": code,
                "version": metric.current_version,
                "default_unit": str(metric.default_unit_id) if metric.default_unit_id else None,
                "reviewed": metric.is_reviewed,
                "active": metric.is_active,
                "method": metric.method,
                "basis": metric.basis,
                "valid_range_min": metric.valid_range_min,
                "valid_range_max": metric.valid_range_max,
                "quality_rules": metric.quality_rules,
            }
            metric.is_reviewed = True
            metric.default_unit_id = units[symbol].id
        db.commit()
        plan = PilotCataloguePlan(
            schema_version=1,
            expected_catalogue_digest=catalogue_snapshot(
                list(metrics.values()), list(units.values()), list(db.scalars(select(UnitAlias)))
            )["catalogue_digest"],
            reviewer="Explicit synthetic regression fixture approval",
            reviewed_at=FIXED_CLOCK,
            metrics=[
                {
                    "metric_id": metrics[code].id,
                    "canonical_unit_id": units[symbol].id,
                    "dimensionless": False,
                    "source_unit_ids": [units[symbol].id],
                    "rationale": "Frozen synthetic input fixture only",
                    "conversions": [],
                }
                for code, symbol in APPROVALS.items()
            ],
        )
        workspace = db.get(Workspace, DEVELOPMENT_SANDBOX_ID)
        timeline = loader.corpus_timeline
        monkeypatch.setattr(
            loader, "corpus_timeline", lambda entries, anchor: timeline(entries, FIXED_CLOCK)
        )
        manifest = manifest_for(case, root.parent / "manifest")
        started = monotonic()
        summary = loader.load_corpus(
            db, manifest, workspace=workspace, actor="scientific-regression", storage_root=root
        )
        elapsed = monotonic() - started
        assert (
            summary.created == summary.expected == 1
            and summary.failed == summary.skipped == summary.adopted == 0
        ), summary
        run = db.scalar(select(Run).where(Run.workspace_id == workspace.id))
        jobs = list(db.scalars(select(IngestionJob)))
        assert jobs and all(job.status == "completed" for job in jobs)
        counts = {
            model.__tablename__: db.query(model).count()
            for model in (MeasurementRaw, MeasurementNormalized, Measurement)
        }
        counts["expected_measurements"] = summary.expected_measurements
        counts["jobs"] = [
            {
                "status": job.status,
                "steps": {
                    key: {
                        field: value
                        for field, value in job.step_details[key].items()
                        if field
                        not in {"elapsed_seconds", "file_path", "rss_bytes", "peak_rss_bytes"}
                    }
                    for key in (
                        "intake",
                        "parse",
                        "normalize",
                        "validate",
                        "curate",
                        "assay_ingest",
                    )
                    if key in job.step_details
                },
            }
            for job in jobs
        ]
        quota = hashlib.sha256(b"Synthetic regression storage allowance").hexdigest()
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=root.stat().st_dev,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest=quota,
            )
        )
        db.add(
            ScientificStorageBudget(
                workspace_id=workspace.id,
                retained_limit_bytes=256 * 1024**2,
                accounted_bytes=0,
                reserved_bytes=0,
                measurement_digest=quota,
            )
        )
        db.commit()
        result = SimpleNamespace(
            engine=engine,
            actor=actor,
            run_id=run.id,
            plan=plan,
            root=root,
            metric_ids={code: metric.id for code, metric in metrics.items()},
            unit_ids={symbol: unit.id for symbol, unit in units.items()},
            original_catalogue=original,
            ingestion=counts,
            import_seconds=elapsed,
        )
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    from app.core import capabilities

    monkeypatch.setattr(
        capabilities, "IMPLEMENTED_CAPABILITIES", frozenset({"planning", "responses"})
    )
    return result


def manifest_for(case, destination):
    destination.mkdir()
    preview = BACKEND / "sample-data/v3/company_history_preview"
    entry = next(
        json.loads(line)
        for line in (preview / "manifest.jsonl").read_text().splitlines()
        if json.loads(line)["corpus_run_key"] == case.manifest_key
    )
    for artifact in case.artifacts:
        source = BACKEND / artifact.path
        (destination / source.name).write_bytes(source.read_bytes())
    entry.update(expected_run_count=1, corpus_fingerprint="0" * 64, entry_fingerprint="0" * 64)
    manifest = SyntheticRunManifest.model_validate(entry)
    manifest = manifest.model_copy(update={"entry_fingerprint": entry_fingerprint(manifest)})
    manifest = manifest.model_copy(
        update={"corpus_fingerprint": sha256_json([manifest_fingerprint_payload(manifest)])}
    )
    path = destination / "manifest.jsonl"
    path.write_text(manifest.model_dump_json() + "\n")
    return path


def identities_for(fixture, case):
    identities = Identities()
    identities.add(fixture.actor.active_workspace.id, "workspace:regression")
    identities.add(fixture.run_id, f"run:{case.key}")
    with Session(fixture.engine) as db:
        for metric in db.scalars(select(MeasurementType)):
            identities.add(metric.id, f"metric:{metric.code}")
        for unit in db.scalars(select(Unit)):
            identities.add(unit.id, f"unit:{unit.symbol}")
        for source in db.scalars(select(DataSource)):
            identities.add(source.id, f"source:{case.key}:{source.checksum}")
            identities.add(source.uploaded_file_id, f"upload:{case.key}:{source.checksum}")
        for segment in db.scalars(select(AcquisitionSourceSegment)):
            origin = f"{identities.canonical(segment.data_source_id)}/{segment.channel_kind}:{segment.channel_key}"
            identities.add(segment.id, f"segment:{origin}")
            identities.add(segment.acquisition_id, f"acquisition:{origin}")
        for mapping in db.scalars(select(MetricMapping)):
            identities.add(
                mapping.id,
                f"mapping:{identities.canonical(mapping.data_source_id)}/{mapping.column_name}",
            )
        for raw in db.scalars(select(MeasurementRaw)):
            identities.add(
                raw.id,
                f"raw:{identities.canonical(raw.data_source_id)}/row:{raw.row_index}/column:{raw.column_name}",
            )
        for normalized in db.scalars(select(MeasurementNormalized)):
            identities.add(
                normalized.id, f"normalized:{identities.canonical(normalized.raw_measurement_id)}"
            )
        for measurement in db.scalars(select(Measurement)):
            identities.add(
                measurement.id,
                f"observation:{identities.canonical(measurement.normalized_measurement_id)}",
            )
        for model, prefix, kind in (
            (RunEvent, "event", "event_type"),
            (ProcessPhase, "phase", "phase_type"),
        ):
            for row in db.scalars(select(model)):
                identities.add(row.id, f"{prefix}:{case.key}:{getattr(row, kind)}")
    return identities


def collect_case(fixture, case):
    identities = identities_for(fixture, case)
    responses, inputs, publications = {}, {}, {}
    started = monotonic()
    for response in case.responses:
        fixture.spec = ScientificSpecV1.model_validate(
            {
                "input": {
                    "metric_id": fixture.metric_ids[response.metric],
                    "source_kind": "measurements",
                },
                "calculation": {"method": response.method},
                "output": {"unit_id": fixture.unit_ids[response.unit]},
                **response.overrides,
            }
        )
        prepared, guard = prepare(fixture)
        context = prepared.context.model_dump(mode="json")
        records = []
        for chunk in prepared.chunks:
            if chunk.kind == "observations":
                for observation in _chunk_records(fixture.root, chunk, lambda: None):
                    record = observation.model_dump(mode="json", exclude={"ingestion_job_id"})
                    if record["unit_evidence"] is not None:
                        record["unit_evidence"] = canonical_unit_evidence(
                            record["unit_evidence"], context
                        )
                    records.append(identities.canonical(record))
        records.sort(key=lambda record: record["observation_id"])
        science = {
            key: context[key] for key in CLASSIFICATION[type(prepared.context)]["science"].split()
        }
        science["plan"] = {
            key: context["plan"][key]
            for key in ("schema_version", "reviewer", "reviewed_at", "consumed_approval")
        }
        science["metric"] = metric_science(science["metric"])
        science["result"].pop("implementation_digest")
        science["result"]["origin_ids"] = [
            json.loads(origin) for origin in science["result"]["origin_ids"]
        ]
        used_units = {
            context["spec"]["output"]["unit_id"],
            context["plan"]["consumed_approval"]["canonical_unit_id"],
            *context["plan"]["consumed_approval"]["source_unit_ids"],
        }
        unit_map = {unit["id"]: unit for unit in science["units"]}
        for identity in tuple(used_units):
            while identity and unit_map[identity]["base_unit_id"]:
                identity = unit_map[identity]["base_unit_id"]
                used_units.add(identity)
        science["units"] = sorted(
            (unit for unit in science["units"] if unit["id"] in used_units),
            key=lambda unit: unit["symbol"],
        )
        science = identities.canonical(science)
        science["prepared_input_digest"] = digest(records)
        science["prepared_input_count"] = len(records)
        responses[response.key] = science
        inputs[response.key] = records
        publications[response.key] = publish(fixture, prepared, guard)
    result = ComparableRecord(
        case=case.key,
        sources=tuple(artifact.model_dump() for artifact in case.artifacts),
        ingestion=identities.canonical(fixture.ingestion),
        catalogue={
            "seed": identities.canonical(fixture.original_catalogue),
            "fixture_approvals": APPROVALS,
        },
        responses=responses,
        reads={},
    )
    return (
        result.model_dump(mode="json"),
        inputs,
        {
            "import_seconds": fixture.import_seconds,
            "evaluation_seconds": monotonic() - started,
            "runtime_python": prepared.context.runtime_python,
            "runtime_implementation": prepared.context.runtime_implementation,
            "resolver_digest": prepared.context.resolver_implementation_digest,
            "evaluator_digest": prepared.context.result.implementation_digest,
        },
        publications,
    )


def canonical_unit_evidence(evidence, context):
    evidence = dict(evidence)
    if "catalogue_fingerprint" in evidence:
        assert evidence["catalogue_fingerprint"] == context["catalogue_fingerprint"]
        evidence["catalogue_fingerprint"] = "current-catalogue:captured-in-context"
    return evidence
