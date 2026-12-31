"""Collect comparable balance inputs and outputs from published response jobs."""

import hashlib
import json
from functools import partial
from time import monotonic
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    DataSource,
    MeasurementType,
    RunSolution,
    SourceProfile,
    SourceProfileRevision,
    UploadedFile,
)
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.services.scientific_catalog import unit_evidence_fingerprints
from tests.balance_response_fixtures import (
    ALIGNED_IVCD,
    CELLS,
    IVCD,
    READINGS,
    VOLUME,
    _amount_growth,
    _bounded_yield,
    _cell_consumption,
    _cells,
    _compute,
    _define,
    _fed_run,
    _formation,
    _inoculate,
    _integrals_spec,
    _measured_formation,
    _review_metrics,
    _scale_formation,
    _withdraw_alignment,
    _write,
    balance_spec,
)
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, profile
from tests.retained_balance_fixtures import _activate, _online, _upload
from tests.retained_replay import _chunk_records, _load_retained_graph
from tests.scientific_regression.records import (
    ComparableRecord,
    canonical_observation,
    digest,
    metric_science,
)
from tests.scientific_regression.runner import identities_for


def _fed_substrate(lab):
    _fed_run(lab)
    return _formation(lab, "glucose")


def _mass_harvest(lab):
    with Session(lab.fixture.engine) as db, db.begin():
        metric = db.scalars(
            select(MeasurementType).where(MeasurementType.code == "feed_delivered")
        ).one()
        metric.default_unit_id = lab.units["g"]
        metric.is_reviewed = True
        lab.metrics[metric.code] = (metric.id, metric.default_unit_id)
    weight, feed = (lab.metrics[code][0] for code in ("vessel_weight", "feed_delivered"))
    _online(
        lab,
        "scale.csv",
        "0,2000,0\n10,1759.6,300\n",
        {"Broth Weight (g)": ("vessel_weight", "g"), "Feed (g)": ("feed_delivered", "g")},
    )
    _write(
        lab,
        "PUT",
        "/volume-source",
        200,
        source="weight_over_density",
        metric_id=str(weight),
        broth_mass_tared=True,
        evaporation={"form": "constant", "g_per_h": 0, "source": "Closed vessel"},
        density={"form": "constant", "g_per_l": 1020, "source": "Pycnometer"},
    )
    _write(lab, "POST", "/solutions", 201, name="Feed", channel_metric_id=str(feed), lines=[])
    headers = ["Sample", "Time (h)", "Draw", "Kind", "Glucose"]
    _upload(
        lab,
        "withdrawals.csv",
        ",".join(headers) + "\nS0,0,0.02,,1\nH5,5,0.5,harvest,1\nS10,10,0.02,,1\n",
        layout=profile(
            headers,
            [
                SAMPLE_CODE,
                HOURS,
                {"role": "sample_volume", "unit": "L"},
                {"role": "withdrawal_kind", "labels": {"harvest": "partial_harvest"}},
                analyte("glucose", "g/L"),
            ],
            target="samples",
            units="none",
        ),
    )
    _inoculate(lab)
    spec = balance_spec("mass_closure:v1")
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 10
    spec["absent_gases"] = ["oxygen", "carbon_dioxide"]
    return spec


def _final_draw_productivity(lab):
    """Open at 1 h and harvest 1.5 L at 4 h between weight readings at 0 h and 5 h."""
    _online(lab, "scale.csv", "0,2000\n5,500\n", {"Broth Weight (g)": ("vessel_weight", "g")})
    _online(
        lab,
        "density.csv",
        "0,1000\n1,1000\n2,1050\n4,1000\n5,1000\n",
        {"Broth density (g/L)": ("broth_density", "g/L")},
    )
    _online(lab, "sampling.csv", "0,0\n5,0\n", {"Sampled volume": ("sampled_volume", "L")})
    weight, density, sampled = (
        str(lab.metrics[code][0]) for code in ("vessel_weight", "broth_density", "sampled_volume")
    )
    _write(
        lab,
        "PUT",
        "/volume-source",
        200,
        source="weight_over_density",
        metric_id=weight,
        broth_mass_tared=True,
        density={"form": "series", "metric_id": density},
    )
    headers = ["Sample", "Time (h)", "Draw", "Kind", "Product"]
    _upload(
        lab,
        "product.csv",
        ",".join(headers) + "\nS1,1,,analytical_sample,4\nH4,4,1.5,final_harvest,12\n",
        layout=profile(
            headers,
            [
                SAMPLE_CODE,
                HOURS,
                {"role": "sample_volume", "unit": "L"},
                {"role": "withdrawal_kind", "labels": {}},
                analyte("lactate_conc", "g/L"),
            ],
            target="samples",
            units="none",
        ),
    )
    for event, hour in (("inoculation", 1), ("Harvest", 4)):
        _write(
            lab,
            "POST",
            "/events",
            201,
            event_type=event,
            event_ts_utc=f"2026-01-01T0{hour}:00:00Z",
        )
    spec = balance_spec("volumetric_productivity:v1", concentration=lab.metrics["lactate_conc"][0])
    spec["inputs"]["sampled_volume"] = {"metric_id": sampled, "source_kind": "measurements"}
    spec["calculation"]["parameters"] = {"max_bracket_gap_hours": 5, "variant": "culture_average"}
    return spec


def _integrals_off_the_ivcd_clock(lab):
    """Leave the cell counts on their own clock beside an imported IVCD on the run clock."""
    _review_metrics(lab, viable_cell_density="cells/mL", ivcd="10^6 cell day/mL")
    cells, *_ = _online(lab, "viable-cells.csv", READINGS, VOLUME | CELLS)
    _online(lab, "reported.csv", ALIGNED_IVCD, IVCD)
    _withdraw_alignment(lab, cells)
    return _integrals_spec(lab)


CASES = {
    "balance-formation": _measured_formation,
    "balance-scale": _scale_formation,
    "balance-fed": _fed_substrate,
    "balance-mass-harvest": _mass_harvest,
    "balance-growth": _amount_growth,
    "balance-bounded-yield": _bounded_yield,
    "balance-bounded-specific-rate": partial(
        _cell_consumption, method="specific_rate:v1", substrate="amino_acids"
    ),
    "balance-bounded-mean-specific-rate": partial(
        _cell_consumption, method="mean_specific_rate:v1", substrate="glucose"
    ),
    "balance-interior-mean-specific-rate": partial(
        _cell_consumption,
        method="mean_specific_rate:v1",
        substrate="glucose",
        readings=((0, 5), (24, "<0.1"), (48, 1)),
        end_volume=1.2,
    ),
    "balance-productivity-final-draw": _final_draw_productivity,
    "balance-integrals-off-ivcd-clock": _integrals_off_the_ivcd_clock,
}


def _resolved_inputs(context, identities):
    inputs = {}
    for key, info in context.inputs.items():
        document = info.model_dump(mode="json", exclude={"plan", "accounting", "metric"})
        document["approval"] = info.plan.consumed_approval.model_dump(mode="json")
        document["metric"] = metric_science(info.metric)
        inputs[key] = document
    snapshot = context.model_dump(
        mode="json",
        include={
            "run_origin_ts_utc",
            "run_origin_kind",
            "run_facts",
            "run_fact_inputs",
            "run_fact_refusal",
            "run_gas_source",
            "metric_identities",
            "species_identities",
            "convention",
            "selected_count",
        },
    )
    snapshot["metric_identities"] = {
        identities.canonical(metric): identity
        for metric, identity in snapshot["metric_identities"].items()
    }
    snapshot["run_facts"]["samples"].sort(key=lambda sample: sample["sample_code"])
    snapshot["inputs"] = inputs
    return identities.canonical(snapshot)


def collect_balance_case(lab, case):
    started = monotonic()
    (response,) = case.responses
    spec = CASES[case.key](lab)
    definitions = _define(lab, **{response.key: spec})
    _activate(lab)
    imported = monotonic()
    (job,) = _compute(lab, definitions)
    published = monotonic()
    cell = _cells(lab, definitions)[response.key]
    assert cell["freshness"] == "current"
    assert cell["analysis_result_id"] == job["result"]["analysis_result_id"]

    fixture = lab.fixture
    identity_fixture = SimpleNamespace(engine=fixture.engine, actor=fixture.actor, run_id=lab.run)
    with Session(fixture.engine) as db:
        run = db.get_one(AnalysisRun, UUID(job["result"]["analysis_run_id"]))
        workspace_id = fixture.actor.active_workspace.id
        context, chunks, sources, formats = _load_retained_graph(
            db, workspace_id, run.input_manifest_id
        )
        fingerprints = unit_evidence_fingerprints(db)
        stored = db.get_one(AnalysisResult, UUID(cell["analysis_result_id"])).scalar_outputs
        uploads = (
            db.scalars(
                select(UploadedFile)
                .join(DataSource, DataSource.uploaded_file_id == UploadedFile.id)
                .where(DataSource.run_id == lab.run)
                .order_by(UploadedFile.filename)
            )
            .unique()
            .all()
        )
        upload_digests = {}
        for upload in uploads:
            assert upload.file_path is not None
            upload_digests[upload.id] = hashlib.sha256(
                (fixture.root / upload.file_path).read_bytes()
            ).hexdigest()
        identities = identities_for(identity_fixture, case, upload_digests=upload_digests)
        for revision, name in db.execute(
            select(SourceProfileRevision, SourceProfile.name)
            .join(SourceProfile, SourceProfileRevision.profile_id == SourceProfile.id)
            .where(SourceProfile.workspace_id == workspace_id)
        ):
            identities.add(revision.profile_id, f"profile:{name}")
            identities.add(revision.id, f"profile:{name}:{revision.revision_number}")
        for solution in db.scalars(select(RunSolution).where(RunSolution.run_id == lab.run)):
            identities.add(solution.id, f"solution:{solution.name}")
    assert stored is not None
    assert cell["scalar"] == stored
    if case.key == "balance-mass-harvest":
        ledger = stored["mass_closure"]
        assert ledger["calculated_end_mass_g"] == pytest.approx(1769.6)
        assert ledger["unaccounted_g"] == pytest.approx(10)

    result = RetainedBalanceResult.model_validate_json(json.dumps(stored))
    observations = sorted(
        (
            canonical_observation(record, fingerprints, identities)
            for chunk, version in zip(chunks, formats, strict=True)
            if chunk.kind == "observations"
            for record in _chunk_records(fixture.root, chunk, lambda: None, version)
        ),
        key=lambda record: json.dumps(record, sort_keys=True),
    )
    resolved = _resolved_inputs(context, identities)
    retained_result = result.model_dump(
        mode="json",
        exclude={"run_id", "implementation_digest", "evaluator_version"},
        exclude_defaults=True,
    )
    actual = ComparableRecord(
        case=case.key,
        sources=tuple(
            {"filename": upload.filename, "sha256": upload_digests[upload.id]} for upload in uploads
        ),
        ingestion={},
        catalogue={},
        responses={
            response.key: {
                "spec": identities.canonical(context.spec.model_dump(mode="json")),
                "prepared_input_count": len(observations),
                "prepared_input_digest": digest({"snapshot": resolved, "records": observations}),
                "retained_sources": sorted(source.sha256 for source in sources),
                "result": identities.canonical(retained_result),
            }
        },
        reads={"representations": ["response-job", "matrix"]},
    )
    return (
        actual.model_dump(mode="json"),
        {response.key: {"snapshot": resolved, "records": observations}},
        {
            "import_seconds": imported - started,
            "evaluation_seconds": published - imported,
            "readback_seconds": monotonic() - published,
            "resolver_digest": context.resolver_implementation_digest,
            "evaluator_digest": result.implementation_digest,
        },
    )
