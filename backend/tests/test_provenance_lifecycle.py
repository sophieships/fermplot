"""Follow a corrected source cell through retained computation and report publication."""

from hashlib import sha256
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ReportPublication, UnitAlias
from tests.artifact_fixtures import (
    Study,
    _detail,
    _table_spec,
    compute_responses,
    series_environment,
)
from tests.balance_response_fixtures import _inoculate
from tests.report_publication_fixtures import (
    _add_board,
    _artifact,
    _pin,
    _place,
    _publish,
    _published,
)
from tests.response_fixtures import _put_responses, _spec, _versions
from tests.retained_balance_fixtures import _activate, _ingested, _upload
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.retained_replay import _chunk_records, _load_retained_execution, replay_retained_scalar
from tests.test_quality_tab_curation import _edit
from tests.unit_resolution_support import keyed

pytestmark = [pytest.mark.integration, pytest.mark.core]

CSV = "Time (h),Glucose (mg/L)\n0,2500\n1,1000\n"


def _first_reading(lab):
    listing = lab.client.get("/api/data/normalized", params={"run_id": str(lab.run)})
    assert listing.status_code == 200, listing.text
    first, second = sorted(listing.json()["measurements"], key=lambda row: row["row_index"])
    assert (first["unit"], first["value_numeric"], second["value_numeric"]) == ("g/L", 2.5, 1)
    return first


def _correct(lab, value):
    edited = lab.client.post(
        "/api/curation/measurements/edit-value",
        headers=keyed({}),
        json=_edit(_first_reading(lab), value),
    )
    assert edited.status_code == 200, edited.text
    return edited.json()["id"]


def _reprocess(lab, source):
    response = lab.client.post(
        f"/api/ingestions/{source}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed({}),
    )
    assert response.status_code == 202, response.text
    job = response.json()["id"]
    assert _ingested(lab, job) == source
    return job


def _matrix_cell(study):
    matrix = study.client.get(f"/api/experiments/{study.experiment_id}/matrix")
    assert matrix.status_code == 200, matrix.text
    [row] = matrix.json()["rows"]
    [cell] = row["cells"]
    return cell


def _retained_cell(lab, source, generation, action):
    metric, unit = lab.metrics["glucose"]
    catalogue = {"metric_id": metric, "unit_id": unit}
    study = Study(
        lab.client, lab.fixture.engine, lab.fixture.actor, catalogue, lab.experiment, [lab.run]
    )
    _activate(lab, extra_source_units={"glucose": [lab.units["mg/L"]]})
    spec = _spec(catalogue, "event_value:v1")
    spec["selection"] = {
        "window": {
            "kind": "event",
            "event": {"policy": "unique_event_kind:v1", "event_kind": "inoculation"},
        }
    }
    spec["calculation"]["parameters"] = {"selection": "exact"}
    label = "Glucose at inoculation"
    authored = _put_responses(
        lab.client,
        lab.experiment,
        {"responses": [{"label": label, "position": 1, "is_primary": True, "spec": spec}]},
    )
    assert authored.status_code == 200, authored.text
    study.spec_version_id = _versions(lab.client, lab.experiment)[label]["active_spec"]["id"]
    compute_responses(study, lab.fixture.root, study.run_ids)
    cell = _matrix_cell(study)
    assert cell["freshness"] == "current" and cell["scalar"]["value"] == 3.25
    with Session(study.engine) as db:
        context, chunks, sources, _ = _load_retained_execution(
            db, study.actor.active_workspace.id, UUID(cell["analysis_run_id"])
        )
    assert context.window.evidence["clock_alignment"]["data_source_id"] == source
    assert [item.sha256 for item in sources] == [sha256(CSV.encode()).hexdigest()]
    records = [
        record
        for chunk in chunks
        for record in _chunk_records(lab.fixture.root, chunk, lambda: None)
    ]
    assert [
        str(row.identity)
        for row in records
        if row.kind == "provenance" and row.category == "curation"
    ] == [action]
    [point] = [row for row in records if row.kind == "observation" and row.origin.row_index == 0]
    assert (str(point.ingestion_job_id), str(point.data_source_id)) == (generation, source)
    assert (point.source_unit_id, point.canonical_unit_id) == (lab.units["mg/L"], unit)
    assert (
        point.reported_value.decode(),
        point.normalized_value.decode(),
        point.canonical_value.decode(),
    ) == (2500, 2.5, 3.25)
    return study, cell


@pytest.mark.parametrize("change", ["source_clock", "curation", "unit"])
def test_published_cell_keeps_its_lineage_and_refuses_stale_republication(lab, monkeypatch, change):
    series_environment(monkeypatch)
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    _inoculate(lab)
    source = _upload(lab, "glucose.csv", CSV, file_kind="timeseries")
    clock = f"/api/data-sources/{source}/clock-alignment"
    aligned = lab.client.put(clock, headers=keyed({}), json={"kind": "run_zero"})
    assert aligned.status_code == 200, aligned.text
    action = _correct(lab, 3.25)
    for _ in range(2):
        generation = _reprocess(lab, source)
        assert _first_reading(lab)["curated_value_numeric"] == 3.25
        [applied] = lab.client.get(lab.url + "/curation-actions").json()["actions"]
        assert applied["id"] == action
        assert applied["replay_outcomes"] == [
            {"data_source_id": source, "outcome": "replayed", "orphan_reason": None}
        ]

    study, cell = _retained_cell(lab, source, generation, action)
    _add_board(study.engine)
    table, head = _artifact(study, _table_spec(study))
    items = [_pin("table", table, head)]
    _place(study, items)
    published = _published(study, items)
    url = published.headers["Location"]
    original = study.client.get(url).json()
    assert original["publication"]["source_status"]["source_state"] == "current"
    assert original["manifest"]["evidence"]["sources"] == [
        {"data_source_id": source, "source_sha256": sha256(CSV.encode()).hexdigest()}
    ]
    [item] = original["manifest"]["items"]
    [frozen] = item["payload"]["matrix"]["rows"][0]["cells"]
    assert frozen["input_manifest_id"] == cell["input_manifest_id"]
    assert frozen["analysis_run_id"] == cell["analysis_run_id"]
    assert frozen["scalar"]["value"] == 3.25

    if change == "source_clock":
        withdrawn = lab.client.delete(clock, headers=keyed({}))
        assert withdrawn.status_code == 200, withdrawn.text
    elif change == "curation":
        _correct(lab, 4.5)
    else:
        with Session(study.engine) as db, db.begin():
            db.add(UnitAlias(unit_id=lab.units["mg/L"], alias="milligrams per liter"))

    reason = "catalogue_changed" if change == "unit" else "run_changed"
    stale = _matrix_cell(study)
    assert stale["freshness"] == "stale" and reason in stale["freshness_reasons"]
    freshness = _detail(study, table["id"])["artifact"]["freshness"]
    assert freshness["data_state"] == "stale" and reason in freshness["reasons"]
    refused = _publish(study, items)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "publication_inputs_changed"
    with Session(study.engine) as db:
        assert list(db.scalars(select(ReportPublication.id))) == [
            UUID(original["publication"]["id"])
        ]
    historical = study.client.get(url).json()
    assert historical["publication"]["source_status"]["source_state"] == "newer"
    assert historical["manifest"] == original["manifest"]
    replayed = replay_retained_scalar(
        study.engine,
        study.actor,
        UUID(cell["analysis_run_id"]),
        storage_root=lab.fixture.root,
        checkpoint=lambda: None,
    )
    assert replayed.value == 3.25
