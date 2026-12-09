"""An assay in moles for a metric held in grams, or the reverse, converts through its species (#2510)."""

import json

import pytest
from sqlalchemy import select, update

from app.db.database import SessionLocal
from app.models.domain import AssayResult, IngestionJob, MeasurementType, Species
from app.services.ingestion_pipeline import AssayRowResolutionError, IngestionPipeline
from app.services.scientific_catalog import CatalogueEpochChanged, unit_evidence_fingerprints
from app.services.scientific_eligibility import assay_ineligibility_reason
from app.workers.ingestion import IngestionWorker
from tests.layout_profile_fixtures import SAMPLE_CODE, analyte, document, timestamp
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
    upload,
)
from tests.value_fidelity_oracle import decode_assay_groups

pytestmark = pytest.mark.integration

ASSAY_CSV = "sample_code,sample_time_hours,analyte,value,unit\n"


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units(
        {
            "total_nitrogen": "g/L",
            "acetate_conc": "g/L",
            "ammonia_conc": "mM",
            "product_concentration": "g/L",
            "broth_density": "g/L",
            "glutamine_conc": "g/L",
        }
    )
    return auth


def _stored(run_id: str) -> list[tuple[AssayResult, str | None]]:
    with SessionLocal() as db:
        results = db.scalars(
            select(AssayResult)
            .where(AssayResult.run_id == run_id)
            .order_by(AssayResult.value_numeric)
        ).all()
        reason = assay_ineligibility_reason(
            AssayResult, unit_fingerprints=unit_evidence_fingerprints(db)
        )
        return [
            (result, db.scalar(select(reason).where(AssayResult.id == result.id)))
            for result in results
        ]


def _read(client, auth: str, run_id: str) -> list[dict]:
    response = client.get(f"/api/runs/{run_id}/assay-results", headers={"Authorization": auth})
    assert response.status_code == 200, response.text
    return sorted(response.json()["assay_results"], key=lambda row: row["value_numeric"])


def test_total_nitrogen_uploaded_as_100_mmol_per_litre_is_stored_as_1_4007_grams_per_litre(
    ingest_env, client
):
    run_id = create_run("total-nitrogen-mmol")
    ingest(
        client,
        ingest_env,
        "nitrogen.csv",
        f"{ASSAY_CSV}S-1,8,total_nitrogen,100,mmol/L\n",
        run_id,
        file_kind="assay",
    )

    (read,) = _read(client, ingest_env, run_id)
    assert (read["value_numeric"], read["unit_symbol"]) == (100.0, "mM")
    assert read["canonical_value_numeric"] == pytest.approx(1.4007, abs=1e-12)
    assert (read["canonical_unit_symbol"], read["canonical_status"]) == ("g/L", "converted")
    ((stored, reason),) = _stored(run_id)
    assert stored.result_metadata is not None
    evidence = stored.result_metadata["scientific_unit_evidence"]
    assert (evidence["species"], evidence["unit_resolution"]) == ("nitrogen", "resolved")
    assert evidence["molar_mass"] == pytest.approx(14.007, abs=1e-12)
    assert reason is None


@pytest.mark.parametrize(
    ("code", "value", "unit", "canonical", "species", "molar_mass"),
    [
        ("acetate_conc", 10, "mmol/L", 0.59044, "acetate", 59.044),
        ("ammonia_conc", 170.31, "mg/L", 10.0, "ammonia", 17.031),
    ],
    ids=["moles-to-grams", "grams-to-moles"],
)
def test_an_assay_in_the_other_amount_is_stored_by_the_formulas_molar_mass_and_names_its_species(
    ingest_env, client, code, value, unit, canonical, species, molar_mass
):
    run_id = create_run(f"species-{code}")
    ingest(
        client,
        ingest_env,
        "species.csv",
        f"{ASSAY_CSV}S-1,8,{code},{value},{unit}\n",
        run_id,
        file_kind="assay",
    )

    ((stored, reason),) = _stored(run_id)
    assert stored.canonical_value_numeric == pytest.approx(canonical, rel=1e-12)
    assert stored.result_metadata is not None
    evidence = stored.result_metadata["scientific_unit_evidence"]
    assert evidence["species"] == species
    assert evidence["molar_mass"] == pytest.approx(molar_mass, rel=1e-12)
    assert reason is None


def test_an_upload_for_a_species_with_no_formula_is_refused_as_today(ingest_env, client):
    run_id = create_run("species-without-formula")
    response = upload(
        client,
        ingest_env,
        "product.csv",
        f"{ASSAY_CSV}S-1,8,acetate_conc,10,mmol/L\nS-2,24,product_concentration,10,mmol/L\n",
        run_id,
        file_kind="assay",
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    with SessionLocal() as db:
        with pytest.raises(AssayRowResolutionError, match="not convertible"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": ingest_env}).json()
    assert (detail["status"], detail["error_code"]) == ("dead_letter", "assay_unit_incompatible")
    assert detail["safe_error_message"] == (
        "Row 3 reports product_concentration in mM, which converts to g/L only through a "
        "species formula, and species product has none. Correct the unit and upload the "
        "file again."
    )
    with SessionLocal() as db:
        job = db.query(IngestionJob).filter(IngestionJob.id == job_id).one()
        assert job.error_detail is not None
        assert {key: job.error_detail[key] for key in ("analyte", "row", "reason", "species")} == {
            "analyte": "product_concentration",
            "row": 3,
            "reason": "species_formula_missing",
            "species": "product",
        }
    assert _stored(run_id) == []


@pytest.mark.parametrize(
    ("code", "reported_as", "refusal"),
    [
        ("broth_density", None, {"reason": "metric_species_missing", "species": None}),
        (
            "glutamine_conc",
            "nitrogen",
            {"reason": "reported_as_not_convertible", "species": "nitrogen"},
        ),
    ],
    ids=["no-species", "two-nitrogens-per-glutamine"],
)
def test_a_manual_assay_with_no_species_to_convert_through_is_refused_naming_why(
    ingest_env, client, code, reported_as, refusal
):
    if reported_as is not None:
        with SessionLocal() as db:
            db.execute(
                update(MeasurementType)
                .where(MeasurementType.code == code)
                .values(reported_as=reported_as)
            )
            db.commit()
    run_id = create_run(f"manual-{code}")
    headers = {"Authorization": ingest_env}
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8},
        headers=keyed(headers),
    )
    assert sample.status_code == 201, sample.text

    refused = client.post(
        f"/api/samples/{sample.json()['result']['id']}/assay-results",
        json={"measurement_type_code": code, "unit_symbol": "mmol/L", "value_numeric": 10},
        headers=keyed(headers),
    )

    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert {key: detail[key] for key in ("code", "analyte", "reason", "species")} == {
        "code": "assay_unit_incompatible",
        "analyte": code,
        **refusal,
    }
    assert _stored(run_id) == []


def test_a_species_formula_change_expires_the_immutable_run_data_address(
    ingest_env,
    client,
    monkeypatch,
):
    monkeypatch.setenv("IMAGE_TAG", "species-catalog-test")
    run_id = create_run("species-cache-address")
    ingest(
        client,
        ingest_env,
        "acetate.csv",
        f"{ASSAY_CSV}S-1,8,acetate_conc,0.5,g/L\nS-2,24,acetate_conc,10,mmol/L\n",
        run_id,
        file_kind="assay",
    )
    headers = {"Authorization": ingest_env}
    path = f"/api/runs/{run_id}/data"
    selection = {"series_representation": "acquisition-v2"}
    first = client.get(path, params=selection, headers=headers).json()
    address = selection | {
        "rev": first["data_revision"],
        "catalog": first["catalog_fingerprint"],
        "release": "species-catalog-test",
    }
    pinned = client.get(path, params=address, headers=headers)
    assert pinned.headers["Cache-Control"] == "private, max-age=31536000, immutable"
    assert sorted(
        row["canonical_value_numeric"]
        for row in decode_assay_groups(pinned.json()["assay_results"])
    ) == [
        0.5,
        pytest.approx(0.59044),
    ]

    with SessionLocal() as db:
        db.execute(
            update(Species).where(Species.code == "acetate").values(formula="C2H4O2", charge=0)
        )
        db.commit()

    stale = client.get(path, params=address, headers=headers)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "run_data_revision_mismatch"
    assert stale.headers["Cache-Control"] == "private, no-store"
    current = client.get(path, params=selection, headers=headers).json()
    assert [
        row["canonical_value_numeric"] for row in decode_assay_groups(current["assay_results"])
    ] == [0.5]
    assert [
        (row["ineligibility_reason"], row["count"])
        for row in current["assay_eligibility_exclusions"]
    ] == [("unit_evidence_unreviewed", 1)]


@pytest.mark.parametrize(
    ("unit", "canonical"),
    [("mg/L", "mM"), ("mg/L", None), ("mM", "mM")],
    ids=["mass-with-canonical", "mass-without-canonical", "molar"],
)
def test_an_ammonium_header_mapped_to_ammonia_can_only_report_moles(
    ingest_env,
    client,
    unit,
    canonical,
):
    if canonical is None:
        with SessionLocal() as db:
            db.execute(
                update(MeasurementType)
                .where(MeasurementType.code == "ammonia_conc")
                .values(default_unit_id=None)
            )
            db.commit()
    run_id = create_run("profiled-ammonium")
    field = f"NH4+ ({unit})"
    layout = document(
        ["Sample", "Drawn", field],
        [SAMPLE_CODE, timestamp(), analyte("ammonia_conc")],
        target="samples",
    )
    amount = "180.39" if unit == "mg/L" else "10"
    uploaded = client.post(
        "/api/upload",
        data={
            "run_id": run_id,
            "file_kind": "assay",
            "timezone": "UTC",
            "layout_profile": json.dumps(layout),
        },
        files={
            "file": (
                "ammonium.csv",
                f"Sample,Drawn,{field}\nS1,2026-11-27T00:00:00Z,{amount}\n",
                "text/csv",
            )
        },
        headers=keyed({"Authorization": ingest_env}),
    )
    assert uploaded.status_code == 202, uploaded.text
    job_id = uploaded.json()["job_id"]

    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        if unit == "mg/L":
            with pytest.raises(AssayRowResolutionError):
                worker.run_once()
        else:
            worker.run_once()

    if unit == "mg/L":
        job = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": ingest_env}).json()
        assert (job["status"], job["error_code"]) == ("dead_letter", "assay_unit_incompatible")
        assert job["safe_error_message"] == (
            "Row 2 reports ammonium in mg/L under the ammonia_conc metric. "
            "Convert the ammonium concentration to mmol/L before uploading again."
        )
        assert _stored(run_id) == []
    else:
        (row,) = _read(client, ingest_env, run_id)
        assert (row["canonical_value_numeric"], row["canonical_unit_symbol"]) == (10.0, "mM")


@pytest.mark.parametrize("edit", ["metric_species", "species_formula"])
def test_changing_the_metric_species_stales_converted_assays_on_a_fixed_nitrogen_basis(
    ingest_env,
    client,
    edit,
):
    with SessionLocal() as db:
        db.execute(
            update(MeasurementType)
            .where(MeasurementType.code == "ammonia_conc")
            .values(reported_as="nitrogen")
        )
        if edit == "species_formula":
            db.execute(update(Species).where(Species.code == "ammonia").values(formula="NH4"))
        db.commit()
    run_id = create_run("fixed-nitrogen-basis")
    ingest(
        client,
        ingest_env,
        "nitrogen.csv",
        f"{ASSAY_CSV}S-1,8,ammonia_conc,10,mM\nS-2,24,ammonia_conc,140.07,mg/L\n",
        run_id,
        file_kind="assay",
    )
    assert [reason for _, reason in _stored(run_id)] == [None, None]

    with SessionLocal() as db:
        if edit == "species_formula":
            db.execute(update(Species).where(Species.code == "ammonia").values(formula="NH3"))
        else:
            db.execute(
                update(MeasurementType)
                .where(MeasurementType.code == "ammonia_conc")
                .values(species="ammonium")
            )
        db.commit()

    assert [(row.canonical_value_numeric, reason) for row, reason in _stored(run_id)] == [
        (10.0, None),
        (pytest.approx(10.0), "unit_evidence_unreviewed"),
    ]


def test_a_catalog_edit_during_csv_assay_resolution_keeps_the_attempt_retryable(
    ingest_env,
    client,
    monkeypatch,
):
    run_id = create_run("assay upload catalog race")
    response = upload(
        client,
        ingest_env,
        "ammonia.csv",
        f"{ASSAY_CSV}S-1,8,ammonia_conc,170.31,mg/L\n",
        run_id,
        file_kind="assay",
    )
    assert response.status_code == 202, response.text
    resolve = IngestionPipeline._resolve_assay_lookups

    def change_basis(pipeline, rows):
        result = resolve(pipeline, rows)
        with SessionLocal() as writer:
            writer.execute(
                update(MeasurementType)
                .where(MeasurementType.code == "ammonia_conc")
                .values(reported_as="glutamine")
            )
            writer.commit()
        return result

    monkeypatch.setattr(IngestionPipeline, "_resolve_assay_lookups", change_basis)
    with SessionLocal() as db:
        with pytest.raises(CatalogueEpochChanged):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    job_id = response.json()["job_id"]
    detail = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": ingest_env}).json()
    assert (detail["status"], detail["error_code"]) == ("pending", "scientific_catalogue_changed")
    assert _stored(run_id) == []
