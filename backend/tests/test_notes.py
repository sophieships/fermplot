"""Workspace discussions across role boundaries, source cells and exports."""

import io
import json
import zipfile
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.models.domain import AuditLog, DataSource, Experiment, Note, Run, Workspace
from app.portable.fermplot.workspace_bundle import verify_workspace_bundle
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    channel_rows,
    create_run,
    ingest,
    ingest_session,
    keyed,
    prepare_ingest_env,
)
from tests.unit_resolution_support import ingest_auth as ingest_auth

pytestmark = [pytest.mark.integration, pytest.mark.core]


def test_discussion_roles_and_erasure(client, ingest_auth):
    author = {"Authorization": ingest_session("technician", name="Pat")}
    peer = {"Authorization": ingest_session("scientist")}
    viewer = {"Authorization": ingest_session("viewer")}
    admin = {"Authorization": ingest_auth}
    run_id = create_run("Batch A")
    path = f"/api/notes/run/{run_id}"
    body = {"text": "Foamed <b>badly</b>", "time_hours": 14}
    assert client.post(path, json=body, headers=keyed(viewer)).status_code == 403
    headers = keyed(author)
    posted = client.post(path, json=body, headers=headers)
    assert posted.status_code == 200, posted.text
    assert client.post(path, json=body, headers=headers).json() == posted.json()
    note_id = posted.json()["result"]["id"]
    item = f"{path}/{note_id}"
    (note,) = client.get(path, headers=viewer).json()
    assert (note["actor_name"], note["time_hours"], note["text"]) == ("Pat", 14, body["text"])
    assert note["created_at"] and not note["edited_at"]
    edit = {"text": "Overflow at feed", "edited_at": note["edited_at"]}
    assert client.patch(item, json=edit, headers=keyed(peer)).status_code == 403
    assert client.delete(item, headers=keyed(peer)).status_code == 403
    assert client.patch(item, json=edit, headers=keyed(author)).is_success
    stale = client.patch(item, json={**edit, "text": "Late edit"}, headers=keyed(admin))
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "note_changed"
    current = client.get(path, headers=viewer).json()[0]
    assert current["edited_at"] and current["text"] == edit["text"]
    reply = {"parent_id": note_id, "text": "Stopped feed"}
    other = create_run("Batch B")
    assert (
        client.post(f"/api/notes/run/{other}", json=reply, headers=keyed(peer)).status_code == 404
    )
    assert client.post(path, json=reply, headers=keyed(peer)).is_success
    assert client.delete(item, headers=keyed(admin)).is_success
    erased, kept = client.get(path, headers=viewer).json()
    assert erased["text"] is None and erased["time_hours"] is None
    assert kept["text"] == reply["text"] and kept["parent_id"] == note_id
    with SessionLocal() as db:
        assert db.get_one(Note, UUID(note_id)).text is None
        history = db.scalars(select(AuditLog).where(AuditLog.target_id == run_id)).all()
        assert len(history) == 4
        snapshots = str([(event.before_json, event.after_json) for event in history])
        assert "Foamed" not in snapshots and "Overflow" not in snapshots
        foreign = Workspace(id=uuid4(), name="Other lab", slug="other-lab")
        db.add(foreign)
        db.flush()
        hidden = Run(id=uuid4(), workspace_id=foreign.id, name="Other batch")
        db.add(hidden)
        db.commit()
        hidden_path = f"/api/notes/run/{hidden.id}"
        db.get_one(Note, UUID(note_id)).run_id = hidden.id
        with pytest.raises(IntegrityError):
            db.flush()
    assert client.get(hidden_path, headers=admin).status_code == 404
    assert client.post(hidden_path, json=body, headers=keyed(admin)).status_code == 404


def test_experiment_reading_search_and_bundles(client, requires_postgres, monkeypatch, tmp_path):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Glucose trace")
    ingest(client, auth, "trace.csv", "Time (h),Glucose (g/L)\n0,3\n20,1\n", run_id)
    (channel,) = channel_rows(run_id, "Glucose (g/L)")
    experiment_id = uuid4()
    with SessionLocal() as db:
        db.add(Experiment(id=experiment_id, name="Trial", workspace_id=INGEST_WORKSPACE_ID))
        db.flush()
        db.get_one(Run, UUID(run_id)).experiment_id = experiment_id
        db.commit()
    point = {
        "data_source_id": str(channel.data_source_id),
        "column_name": channel.column_name,
        "row_index": channel.row_index[1],
    }
    path = f"/api/notes/experiment/{experiment_id}"
    body = {"text": "Vial leaked", "point": point, "run_id": run_id}
    missing = {**body, "point": {**point, "row_index": 900}}
    assert client.post(path, json=missing, headers=keyed(headers)).status_code == 404
    posted = client.post(path, json=body, headers=keyed(headers))
    assert posted.status_code == 200, posted.text
    (note,) = client.get(path, headers=headers).json()
    assert note["time_hours"] == 20 and note["row_index"] == point["row_index"]
    assert client.get(f"/api/notes/run/{run_id}", headers=headers).json() == [note]
    found = client.get("/api/runs?search=LEAKED", headers=headers).json()["runs"]
    assert [row["id"] for row in found] == [run_id]
    studies = client.get("/api/experiments?search=leaked", headers=headers).json()["experiments"]
    assert [row["id"] for row in studies] == [str(experiment_id)]
    export = client.get(f"/api/runs/{run_id}/export?include=metadata", headers=headers)
    assert export.status_code == 200, export.text
    with zipfile.ZipFile(io.BytesIO(export.content)) as bundle:
        assert json.loads(bundle.read("run.json"))["notes"] == [note]
    workspace = client.get("/api/workspace-export", headers=headers)
    assert workspace.status_code == 200, workspace.text
    archive = tmp_path / "workspace.zip"
    archive.write_bytes(workspace.content)
    assert verify_workspace_bundle(archive).errors == []
    with zipfile.ZipFile(archive) as bundle:
        assert json.loads(bundle.read("notes.jsonl")) == note
    assert client.post(path, json={"text": "Study logistics"}, headers=keyed(headers)).is_success
    assert not client.get("/api/runs?search=logistics", headers=headers).json()["runs"]
    assert client.get("/api/experiments?search=logistics", headers=headers).json()["experiments"]


@pytest.mark.parametrize("absolute", [True, False], ids=["timestamp", "relative"])
def test_pins_follow_their_time_frame(client, requires_postgres, monkeypatch, tmp_path, absolute):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Clock change")
    path = f"/api/notes/run/{run_id}"
    data = (
        "Timestamp,Glucose (g/L)\n2025-01-01T08:00:00Z,3\n2025-01-01T22:00:00Z,1\n"
        if absolute
        else "Time (h),Glucose (g/L)\n0,3\n14,1\n"
    )
    ingest(client, auth, "late.csv", data, run_id)
    if not absolute:
        assay = "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,1,g/L\n"
        result = ingest(client, auth, "assay.csv", assay, run_id, file_kind="assay")
        assert result["status"] == "completed", result
    (channel,) = channel_rows(run_id, "Glucose (g/L)")
    point = {
        "data_source_id": str(channel.data_source_id),
        "column_name": channel.column_name,
        "row_index": channel.row_index[1],
    }
    for body in ({"text": "Time", "time_hours": 14}, {"text": "Cell", "point": point}):
        assert client.post(path, json=body, headers=keyed(headers)).is_success

    def pins():
        return {n["text"]: n["time_hours"] for n in client.get(path, headers=headers).json()}

    def declare(hour):
        response = client.patch(
            f"/api/runs/{run_id}",
            json={"origin_ts_utc": f"2025-01-01T{hour}:00:00Z", "change_reason": "correction"},
            headers=keyed(headers),
        )
        assert response.is_success, response.text

    if absolute:
        earlier = "Timestamp,Glucose (g/L)\n2025-01-01T06:00:00Z,5\n2025-01-01T07:00:00Z,4\n"
        ingest(client, auth, "early.csv", earlier, run_id)
        assert pins() == {"Time": 16, "Cell": 16}
    else:
        declare("06")
    declare("09")
    hour = 13 if absolute else 14
    assert pins() == {"Time": hour, "Cell": hour}
    export = client.get(f"/api/runs/{run_id}/export?include=metadata", headers=headers)
    with zipfile.ZipFile(io.BytesIO(export.content)) as bundle:
        notes = json.loads(bundle.read("run.json"))["notes"]
        assert [note["time_hours"] for note in notes] == [hour, hour]
    with SessionLocal() as db:
        db.delete(channel)
        db.commit()
    assert pins() == {"Time": hour, "Cell": None}
    with SessionLocal() as db:
        db.delete(db.get_one(DataSource, channel.data_source_id))
        db.commit()
    cell = next(n for n in client.get(path, headers=headers).json() if n["text"] == "Cell")
    assert cell["data_source_id"] is cell["time_hours"] is None
    assert cell["column_name"] == channel.column_name and cell["row_index"] == point["row_index"]
