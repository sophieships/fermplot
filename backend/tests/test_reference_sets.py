from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import COMPANY_HISTORY_ID
from app.models.domain import AuditLog, Run, RunEvent
from tests.planning_fixtures import _execution_rows, _planning_role
from tests.planning_fixtures import planning as planning
from tests.scientific_query_fixtures import BASE_TS, _metric_type
from tests.scientific_read_fixtures import curated_measurement, establish_scientific_read_fixture

pytestmark = pytest.mark.integration


def _save(client, ids):
    res = client.post(
        "/api/reference-sets",
        json={"name": "Seed train", "run_ids": ids},
        headers={"Idempotency-Key": "seed-train-reference"},
    )
    assert res.status_code == 201, res.text
    return res.json()["result"]["id"]


@pytest.mark.reference
def test_irregular_readings_use_the_local_range_and_stop_at_a_missing_value(planning):
    client, engine, _ = planning
    target, *refs = _execution_rows(engine, statuses=("completed",) * 5)
    with Session(engine) as db:
        metric = _metric_type(db)
        for key, samples in zip(
            [target, *refs],
            [
                [(0, 1), (1, 10), (2, 2), (3, 9), (4, 6)],
                [(0, 2), (2, 4), (4, 6)],
                [(0, 4), (2, 6), (3, 7), (4, 8)],
                [(0, 6), (2, 8), (3, 9), (4, 10)],
                [(0, 8), (2, 10)],
            ],
            strict=True,
        ):
            run = db.get(Run, UUID(key))
            readings = [
                curated_measurement(
                    run,
                    metric,
                    time_hours=h,
                    value=y,
                    quality="bad" if key == refs[2] and h == 3 else "good",
                )
                for h, y in samples
            ]
            establish_scientific_read_fixture(db, readings=readings)
        db.commit()
    set_id = _save(client, refs)
    response = client.get(f"/api/reference-sets/{set_id}/runs/{target}")
    assert response.status_code == 200, response.text
    [band] = response.json()["bands"]

    def point(t):
        i = band["hours"].index(t)
        return tuple(band[k][i] for k in ("n", "low", "median", "high"))

    assert point(1) == (4, 3, 6, 9)
    assert point(3) == (2, None, None, None)
    assert point(4) == (3, 6, 8, 10)
    assert band["individual"][refs[0]][band["hours"].index(3)] == 5
    assert {row["hours"]: row["difference"] for row in band["differences"]} == {
        0: -1,
        1: 1,
        2: -2,
    }


def test_saved_membership_replays_and_archiving_stops_the_comparison(planning):
    client, engine, _ = planning
    target, ref = _execution_rows(engine, statuses=("completed",) * 2)
    key = _save(client, [ref])
    assert _save(client, [ref]) == key
    [saved] = client.get("/api/reference-sets").json()
    assert saved == {
        "name": "Seed train",
        "id": key,
        "record_revision": "1",
        "run_ids": [ref],
        "archived": False,
        "archived_run_ids": [],
        "names": {ref: "Execution 1"},
    }
    duplicate = client.post(
        "/api/reference-sets",
        json={"name": "Seed train", "run_ids": [target]},
        headers={"Idempotency-Key": "different-members"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "reference_name_taken"
    path = f"/api/reference-sets/{key}/runs/"
    assert client.get(path + ref).status_code == 422
    assert client.get(path + target).json()["bands"] == []
    with Session(engine) as db:
        metric = _metric_type(db)
        for key, value in [(ref, 4), (target, 5)]:
            run = db.get(Run, UUID(key))
            assert run is not None
            run.data_revision += 1
            reading = curated_measurement(run, metric, time_hours=0, value=value, quality="good")
            establish_scientific_read_fixture(db, readings=[reading])
        db.commit()
    [panel] = client.get(path + target).json()["bands"]
    assert panel["individual"] == {ref: [4]}
    assert panel["differences"] == []
    assert client.get(path + target + "?event_anchor_kind=inoculation").json()["bands"] == []
    with Session(engine) as db:
        run = db.get(Run, UUID(ref))
        assert run is not None
        run.status = "archived"
        db.commit()
    assert client.get("/api/reference-sets").json()[0]["archived_run_ids"] == [ref]
    assert client.get(path + target).status_code == 409


@pytest.mark.reference
def test_inoculation_aligns_three_references_and_names_the_missing_anchor(planning):
    client, engine, _ = planning
    target, *refs = _execution_rows(engine, statuses=("completed",) * 5)
    with Session(engine) as db:
        metric = _metric_type(db)
        db.add(
            RunEvent(
                run_id=UUID(target),
                event_type="inoculation",
                event_ts_utc=BASE_TS + timedelta(minutes=30),
                time_source="manual",
            )
        )
        for hour, key in enumerate([target, *refs]):
            run = db.get(Run, UUID(key))
            start = BASE_TS + timedelta(hours=hour)
            if key != refs[-1]:
                db.add(
                    RunEvent(
                        run_id=UUID(key),
                        event_type="inoculation",
                        event_ts_utc=start,
                        time_source="manual",
                    )
                )
            reading = curated_measurement(
                run,
                metric,
                time_hours=hour + 1,
                ts_utc=start + timedelta(hours=1),
                value=hour + 1,
                quality="good",
            )
            establish_scientific_read_fixture(db, readings=[reading])
        db.commit()
    path = f"/api/reference-sets/{_save(client, refs)}/runs/{target}"
    [band] = client.get(path + "?event_anchor_kind=inoculation").json()["bands"]
    assert (band["hours"], band["n"], band["median"]) == ([1], [3], [3])
    assert band["excluded"] == {refs[-1]: "no_anchor"}
    missing = client.get(path + "?event_anchor_kind=induction").json()
    assert missing["withheld"][0]["reason"] == "no_anchor"
    second = client.get(path + "?event_anchor_kind=inoculation&occurrence=second")
    assert second.status_code == 200, second.text
    [withheld] = second.json()["withheld"]
    assert withheld["reason"] == "no_matching_references"
    assert withheld["excluded"] == dict.fromkeys(refs, "no_anchor")


def test_scientist_replaces_members_once_and_cannot_overwrite_a_newer_revision(planning):
    client, engine, actor = planning
    target, first, *others = _execution_rows(engine, statuses=("completed",) * 50)
    key = _save(client, [first])
    path = f"/api/reference-sets/{key}"
    headers = {"Idempotency-Key": "replace-run-members", "If-Match": f'"reference_set:{key}:1"'}
    body = {"name": "Weekly runs", "run_ids": others}
    changed = client.put(path, json=body, headers=headers)
    assert changed.status_code == 200, changed.text
    assert client.put(path, json=body, headers=headers).headers["Command-Replayed"] == "true"
    assert (
        client.put(
            path, json=body, headers={**headers, "Idempotency-Key": "outdated-members"}
        ).status_code
        == 412
    )
    [saved] = client.get("/api/reference-sets").json()
    assert saved["name"] == "Weekly runs" and len(saved["run_ids"]) == 48
    result = client.get(f"{path}/runs/{target}").json()
    assert result["record_revision"] == "2" and len(result["input_revisions"]) == 49
    with Session(engine) as db:
        [audit] = db.scalars(
            select(AuditLog).where(AuditLog.target_id == key, AuditLog.action == "update")
        )
        assert audit.actor == actor.display_name
        assert audit.before_json is not None and audit.after_json is not None
        assert audit.before_json["run_ids"] == [first]
        assert audit.after_json["name"] == "Weekly runs"


def test_reference_edits_refuse_foreign_and_archived_runs_and_viewers(planning):
    client, engine, actor = planning
    first, archived = _execution_rows(engine, statuses=("completed", "archived"))
    key = _save(client, [first])
    with Session(engine) as db:
        other = Run(workspace_id=COMPANY_HISTORY_ID, name="Other workspace", status="completed")
        db.add(other)
        db.commit()
        foreign = str(other.id)

    def edit(member):
        return client.put(
            f"/api/reference-sets/{key}",
            headers={
                "Idempotency-Key": f"replace-{member}",
                "If-Match": f'"reference_set:{key}:1"',
            },
            json={"name": "Other runs", "run_ids": [member]},
        )

    assert edit(foreign).status_code == 404
    assert edit(archived).status_code == 404
    _planning_role(engine, actor, "viewer")
    assert edit(first).status_code == 403
    [saved] = client.get("/api/reference-sets").json()
    assert saved["name"] == "Seed train" and saved["run_ids"] == [first]
