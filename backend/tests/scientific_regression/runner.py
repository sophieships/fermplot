"""Run frozen bytes through ingestion and retained scalar publication."""

import hashlib
import json
from datetime import datetime, timezone
from fractions import Fraction
from time import monotonic
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.corpus import loader
from app.db.corpus.fingerprint import entry_fingerprint, manifest_fingerprint_payload
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    Acquisition,
    AcquisitionSourceSegment,
    AssayResult,
    DataSource,
    DataSourceOriginProvenance,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    ProcessPhase,
    RetainedStorageCapacity,
    Run,
    RunEvent,
    Sample,
    ScientificStorageBudget,
    SourceClockAlignment,
    Unit,
    UploadedFile,
    Workspace,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.catalogue_readiness import PilotCataloguePlan, RateApproval, RateUnitPin
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.run_temporal_boundaries import declare_run_origin
from app.services.scientific_rate_units import set_rate_unit
from tests.corpus_loader_fixtures import adopt_corpus_gas_units
from tests.retained_execution_fixtures import prepare, publish
from tests.retained_replay import _chunk_records
from tests.scientific_regression.edge_fixtures import (
    ABSENT_ACQUISITION,
    ABSENT_RUN,
    confirm_probes,
    create_aligned_marks,
    create_manual_edges,
    create_reporting_limit_assays,
    reporting_limit_input,
)
from tests.scientific_regression.profile import BACKEND
from tests.scientific_regression.records import (
    CLASSIFICATION,
    ComparableRecord,
    Identities,
    canonical_observation,
    digest,
    metric_science,
    science_fields,
)

FIXED_CLOCK = datetime(2026, 1, 1, tzinfo=timezone.utc)
APPROVALS = {"product_concentration": "g/L", "temperature": "C", "do": "%", "glucose": "g/L"}
CONVERSIONS = {
    "product_concentration": ("fixture-mg/L", "1000", "1"),
    "temperature": ("fixture-F", "32", "0"),
}


def fixture_setup(engine, root, case, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    root.mkdir()
    if case.kind == "preview":
        adopt_corpus_gas_units()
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
        for symbol, base, factor, offset in (
            ("fixture-mg/L", "g/L", Fraction(1, 1000), Fraction(0)),
            ("fixture-F", "C", Fraction(5, 9), Fraction(-160, 9)),
        ):
            assert symbol not in units, f"fixture unit collides with catalogue: {symbol}"
            unit = Unit(
                id=uuid4(),
                symbol=symbol,
                name=symbol,
                unit_type="synthetic regression",
                base_unit_id=units[base].id,
            )
            unit.set_conversion_factor(factor)
            unit.set_conversion_offset(offset)
            db.add(unit)
            units[symbol] = unit
        if case.kind in {"rate", "aligned"}:
            inverse = Unit(
                id=uuid4(),
                symbol="fixture-1/h",
                name="Fixture inverse native hour",
                unit_type="synthetic regression rate",
            )
            db.add(inverse)
            units[inverse.symbol] = inverse
        db.flush()
        original = {}
        for code in set(APPROVALS) | set(case.quality_setup):
            symbol = APPROVALS.get(code)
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
            if symbol is not None:
                metric.is_reviewed = True
                metric.default_unit_id = units[symbol].id
            for field, value in case.quality_setup.get(code, {}).items():
                assert field in {"quality_rules", "valid_range_min", "valid_range_max"}
                setattr(metric, field, value)
        db.commit()
        plan = PilotCataloguePlan(
            schema_version=2,
            expected_catalogue_digest=catalogue_snapshot(*load_bounded_catalogue(db))[
                "catalogue_digest"
            ],
            reviewer="Explicit synthetic regression fixture approval",
            reviewed_at=FIXED_CLOCK,
            metrics=[
                {
                    "metric_id": metrics[code].id,
                    "canonical_unit_id": units[symbol].id,
                    "absent_unit": "withhold",
                    "source_unit_ids": [units[symbol].id]
                    + ([units[CONVERSIONS[code][0]].id] if code in CONVERSIONS else []),
                    "rationale": "Frozen synthetic input fixture only",
                    "conversions": [
                        {
                            "source_unit_id": units[CONVERSIONS[code][0]].id,
                            "input_value": CONVERSIONS[code][1],
                            "expected_value": CONVERSIONS[code][2],
                        }
                    ]
                    if code in CONVERSIONS
                    else [],
                }
                for code, symbol in APPROVALS.items()
            ],
        )
        if case.kind in {"rate", "aligned"}:
            pins = {}
            rate_approvals = {}
            for response in case.responses:
                rate = response.rate
                if rate is None or units[response.unit].id in pins:
                    continue
                output, basis = units[response.unit], units[rate.input_basis_unit]
                pin = RateUnitPin(
                    output_unit_id=output.id,
                    numerator_unit_id=basis.id if rate.fit == "linear" else None,
                )
                set_rate_unit(
                    db,
                    pin,
                    operator="Scientific regression fixture",
                    rationale="Independent three-observation native-hour golden",
                )
                pins[output.id] = pin
                rate_approvals.setdefault(metrics[response.metric].id, []).append(
                    RateApproval(
                        fit=rate.fit,
                        input_basis={"unit_id": basis.id},
                        output_unit_id=output.id,
                        rationale="Reviewed synthetic ratio-scale input; exact binary64 rate golden",
                    )
                )
            plan = PilotCataloguePlan.model_validate_json(
                plan.model_copy(
                    update={
                        "metrics": [
                            approval.model_copy(
                                update={"rate_approvals": rate_approvals[approval.metric_id]}
                            )
                            if approval.metric_id in rate_approvals
                            else approval
                            for approval in plan.metrics
                        ],
                        "rate_units": list(pins.values()),
                    }
                ).model_dump_json()
            )
            db.commit()
        workspace = db.get_one(Workspace, DEVELOPMENT_SANDBOX_ID)
        timeline = loader.corpus_timeline
        monkeypatch.setattr(
            loader, "corpus_timeline", lambda entries, anchor: timeline(entries, FIXED_CLOCK)
        )
        started = monotonic()
        if case.kind == "preview":
            manifest = manifest_for(case, root.parent / "manifest")
            summary = loader.load_corpus(
                db, manifest, workspace=workspace, actor="scientific-regression", storage_root=root
            )
            assert (
                summary.created == summary.expected == 1
                and summary.failed == summary.skipped == summary.adopted == 0
            ), summary
            run = db.scalar(select(Run).where(Run.workspace_id == workspace.id))
            expected_measurements = summary.expected_measurements
        else:
            run = ingest_case_inputs(db, workspace, case, root)
            expected_measurements = None
        if case.kind == "edge":
            create_manual_edges(db, run, metrics["temperature"])
            db.commit()
        if case.kind == "censoring":
            reporting = reporting_limit_input()
            create_reporting_limit_assays(
                db, run, metrics["temperature"], reporting["method"], reporting["readings"]
            )
            db.commit()
        if case.kind == "aligned":
            create_aligned_marks(db, run, FIXED_CLOCK)
            db.commit()
            declare_alignment(engine, actor, db, run)
        elapsed = monotonic() - started
        jobs = list(
            db.scalars(select(IngestionJob).order_by(IngestionJob.started_at, IngestionJob.id))
        )
        assert bool(jobs) == (case.kind != "censoring")
        assert all(job.status == "completed" for job in jobs)
        channels = list(db.scalars(select(MeasurementChannel)))
        counts = {
            "measurement_channels": len(channels),
            "measurement_points": sum(channel.point_count for channel in channels),
            "expected_measurements": expected_measurements,
        }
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
        metric_codes = {metric.id: code for code, metric in metrics.items()}
        quality_flags: list[dict[str, Any]] = []
        for channel in channels:
            if not channel.flag_detail or channel.measurement_type_id is None:
                continue
            qualities = channel.quality or [0] * channel.point_count
            code = metric_codes[channel.measurement_type_id]
            for pos, row_idx in enumerate(channel.row_index):
                flags = channel.flag_detail.get(str(row_idx))
                if flags:
                    quality_flags.append(
                        {
                            "metric": code,
                            "origin": {
                                "column_name": channel.column_name,
                                "row_index": row_idx,
                            },
                            "time_hours": channel.time_hours[pos],
                            "quality": CHANNEL_QUALITY_CODES[qualities[pos]],
                            "flags": flags,
                        }
                    )
        quality_flags.sort(
            key=lambda item: (
                item["metric"],
                item["origin"]["column_name"],
                item["origin"]["row_index"],
            )
        )
        counts["quality_flags"] = quality_flags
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
            quality_setup=case.quality_setup,
        )
    return result


def declare_alignment(engine, actor, db, run):
    """Declare the run's elapsed-time source aligned through the public command."""
    from tests.scientific_regression.readback import _client

    source = db.scalars(
        select(DataSource).where(
            DataSource.run_id == run.id,
            DataSource.origin_provenance == DataSourceOriginProvenance.RELATIVE_FRAME,
        )
    ).one()
    with _client(SimpleNamespace(engine=engine, actor=actor)) as client:
        response = client.put(
            f"/api/data-sources/{source.id}/clock-alignment",
            json={"kind": "run_zero"},
            headers={"Idempotency-Key": str(uuid4())},
        )
    assert response.status_code == 200, response.text


def ingest_case_inputs(db, workspace, case, root):
    run = Run(id=uuid4(), workspace_id=workspace.id, name=case.key, status="completed")
    db.add(run)
    db.flush()
    if case.run_origin == "declared":
        declare_run_origin(db, run, FIXED_CLOCK)
    for artifact in case.artifacts:
        if artifact.path.endswith(".csv"):
            ingest_source(db, workspace, run, case, artifact, root)
    expected_origin = None if case.run_origin == "none" else case.run_origin
    assert run.origin_kind == expected_origin, (case.key, run.origin_kind)
    return run


def ingest_source(db, workspace, run, case, artifact, root):
    path = BACKEND / artifact.path
    uploaded = UploadedFile(
        id=uuid4(), workspace_id=workspace.id, filename=path.name, file_size=path.stat().st_size
    )
    db.add(uploaded)
    db.flush()
    source = DataSource(
        id=uuid4(),
        workspace_id=workspace.id,
        run_id=run.id,
        uploaded_file_id=uploaded.id,
        source_type="csv_upload",
        source_kind="timeseries",
        source_name=case.key,
        checksum=artifact.sha256,
    )
    db.add(source)
    db.flush()
    if case.kind == "edge":
        confirm_probes(db, source)
    retained = root / str(source.id) / path.name
    retained.parent.mkdir()
    retained.write_bytes(path.read_bytes())
    uploaded.file_path = str(retained.relative_to(root))
    job = IngestionPipeline(db).run(
        file_path=str(retained),
        data_source_id=str(source.id),
        run_id=str(run.id),
        timezone="UTC",
        actor="scientific-regression",
        workspace_id=workspace.id,
    )
    assert job.status == "completed", job.error_message
    uploaded.status = "completed"
    db.commit()


def response_spec(fixture, response):
    input_spec = {
        "metric_id": fixture.metric_ids[response.metric],
        "source_kind": response.source_kind,
        "assay_method": response.assay_method,
    }
    if response.binding_missing:
        input_spec["acquisition_selection"] = {
            "policy": "explicit_per_run:v1",
            "bindings": [{"run_id": ABSENT_RUN, "acquisition_id": ABSENT_ACQUISITION}],
        }
    return ScientificSpecV1.model_validate(
        {
            "input": input_spec,
            "calculation": {
                "method": response.method,
                **(
                    {
                        "parameters": {
                            "fit": response.rate.fit,
                            "input_basis": {
                                "unit_id": fixture.unit_ids[response.rate.input_basis_unit]
                            },
                        }
                    }
                    if response.rate is not None
                    else {}
                ),
            },
            "output": {"unit_id": fixture.unit_ids[response.unit]},
            **response.overrides,
        }
    )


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
        update={
            "corpus_fingerprint": canonical_digest(
                [manifest_fingerprint_payload(manifest)], ASCII_COMPACT
            )
        }
    )
    path = destination / "manifest.jsonl"
    path.write_text(manifest.model_dump_json() + "\n")
    return path


def identities_for(fixture, case, *, upload_digests=None):
    identities = Identities()
    run_sources = select(DataSource.id).where(DataSource.run_id == fixture.run_id)
    identities.add(fixture.actor.active_workspace.id, "workspace:regression")
    identities.add(fixture.run_id, f"run:{case.key}")
    identities.add(ABSENT_RUN, "fixture:absent-run-binding")
    identities.add(ABSENT_ACQUISITION, "fixture:absent-acquisition-binding")
    with Session(fixture.engine) as db:
        for metric in db.scalars(select(MeasurementType)):
            identities.add(metric.id, f"metric:{metric.code}")
        for unit in db.scalars(select(Unit)):
            identities.add(unit.id, f"unit:{unit.symbol}")
        sources = {
            source.id: source
            for source in db.scalars(select(DataSource).where(DataSource.id.in_(run_sources)))
        }
        for source in sources.values():
            identities.add(source.id, f"source:{case.key}:{source.checksum}")
            if source.uploaded_file_id not in sources:
                upload_digest = (
                    source.checksum
                    if upload_digests is None
                    else upload_digests[source.uploaded_file_id]
                )
                identities.add(source.uploaded_file_id, f"upload:{case.key}:{upload_digest}")
        for segment in db.scalars(
            select(AcquisitionSourceSegment).where(
                AcquisitionSourceSegment.data_source_id.in_(run_sources)
            )
        ):
            origin = f"{identities.canonical(segment.data_source_id)}/{segment.channel_kind}:{segment.channel_key}"
            identities.add(segment.id, f"segment:{origin}")
            identities.add(segment.acquisition_id, f"acquisition:{origin}")
        for mapping in db.scalars(
            select(MetricMapping).where(MetricMapping.data_source_id.in_(run_sources))
        ):
            identities.add(
                mapping.id,
                f"mapping:{identities.canonical(mapping.data_source_id)}/{mapping.column_name}",
            )
        for sample in db.scalars(select(Sample).where(Sample.run_id == fixture.run_id)):
            identities.add(sample.id, f"sample:{case.key}:{sample.sample_code}")
        for assay in db.scalars(select(AssayResult).where(AssayResult.run_id == fixture.run_id)):
            if assay.method in {"zero", "censored", "projection"}:
                identity = f"manual:{case.key}:{assay.method}"
            else:
                identity = f"assay:{identities.canonical(assay.sample_id)}:{identities.canonical(assay.measurement_type_id)}:{assay.method}"
            identities.add(assay.id, identity)
            acquisition = db.get_one(Acquisition, assay.acquisition_id)
            if acquisition.native_origin["kind"] == "manual_entry":
                if "assay_set" in acquisition.native_origin:
                    metric = identities.canonical(assay.measurement_type_id)
                    identity = f"manual-set:{case.key}:{metric}:{assay.method}"
                identities.add(acquisition.id, f"acquisition:{identity}")
        for alignment in db.scalars(
            select(SourceClockAlignment).where(SourceClockAlignment.data_source_id.in_(run_sources))
        ):
            stable = f"alignment:{identities.canonical(alignment.data_source_id)}"
            identities.add(alignment.id, stable)
            identities.add(alignment.principal_id, "principal:scientific-regression")
            identities.add(alignment.declared_at.isoformat(), f"{stable}/declared_at")
        for model, prefix, kind in (
            (RunEvent, "event", "event_type"),
            (ProcessPhase, "phase", "phase_type"),
        ):
            for row in db.scalars(select(model).where(model.run_id == fixture.run_id)):
                identities.add(row.id, f"{prefix}:{case.key}:{getattr(row, kind)}")
    return identities


def collect_case(fixture, case):
    from app.services.scientific_catalog import unit_evidence_fingerprints

    with Session(fixture.engine) as db:
        fingerprints = unit_evidence_fingerprints(db)
    identities = identities_for(fixture, case)
    responses, inputs, publications = {}, {}, {}
    started = monotonic()
    for response in case.responses:
        fixture.spec = response_spec(fixture, response)
        prepared, guard = prepare(fixture)
        context = prepared.context.model_dump(mode="json")
        records = []
        for chunk in prepared.chunks:
            if chunk.kind == "observations":
                for observation in _chunk_records(fixture.root, chunk, lambda: None):
                    records.append(canonical_observation(observation, fingerprints, identities))
        records.sort(
            key=lambda record: json.dumps(
                [record["origin"], record["assay_result_id"]], sort_keys=True
            )
        )
        science = science_fields(type(prepared.context), context)
        science["plan"] = {
            key: context["plan"][key]
            for key in CLASSIFICATION[type(prepared.context.plan)]["science"].split()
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
        if "rate" in context:
            used_units.update(
                {
                    context["rate"]["approval"]["input_basis"]["unit_id"],
                    context["rate"]["relation"]["numerator_unit_id"],
                }
            )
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
        science["retained_sources"] = sorted(
            (
                identities.canonical(
                    {
                        key: source.model_dump(mode="json")[key]
                        for group in ("science", "identity")
                        for key in CLASSIFICATION[type(source)][group].split()
                    }
                )
                for source in prepared.sources
            ),
            key=lambda source: (source["data_source_id"], source["role"]),
        )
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
            "fixture_quality_setup": identities.canonical(fixture.quality_setup),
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
