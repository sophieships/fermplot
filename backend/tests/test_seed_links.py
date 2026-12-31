import json
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import pytest
from psycopg.errors import CheckViolation
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import Run, SeedLink
from app.portable.fermplot.workspace_bundle import verify_workspace_bundle
from tests.database_synchronization import wait_for_blocked_session
from tests.delegated_fixtures import ADMIN, FIRST_RUN, HUMAN, SECOND_RUN, _bearer, _mint, _sign_in
from tests.delegated_fixtures import delegated as delegated
from tests.response_fixtures import _experiment_with_runs
from tests.response_fixtures import responses as responses
from tests.unit_resolution_support import keyed

pytestmark = [pytest.mark.integration, pytest.mark.core]


def _edit(client, run_id, **changes):
    return client.post(
        f"/api/runs/{run_id}/seed-links",
        headers=keyed({}),
        json={"change_reason": "correction", **changes},
    )


def test_seed_train_branches_and_rejects_a_cyclic_batch(responses):
    client, engine, *_ = responses
    _, ids, _ = _experiment_with_runs(client, engine, runs=4)
    flask, seed, first, second = map(str, ids)
    added = _edit(
        client,
        flask,
        add=[
            {"run_id": flask, "bank": "Working bank", "lot": "A", "passage": 0},
            {
                "run_id": seed,
                "source_run_id": flask,
                "transferred_at": "2026-01-01T10:00:00+01:00",
                "volume_ml": 5,
            },
            {"run_id": first, "source_run_id": seed},
            {"run_id": second, "source_run_id": seed},
            {"run_id": second, "source_run_id": flask},
        ],
    )
    assert added.status_code == 200, added.text
    refused = _edit(
        client,
        first,
        add=[{"run_id": first, "bank": "Unused"}, {"run_id": flask, "source_run_id": first}],
    )
    assert refused.status_code == 409, refused.text
    assert "Row 2 would create a loop" in refused.json()["detail"]["message"]
    links = client.get("/api/seed-links").json()["links"]
    assert len(links) == 5
    transfer = next(row for row in links if row["run_id"] == seed)
    assert transfer["transferred_at"] == "2026-01-01T09:00:00Z"
    assert transfer["volume_ml"] == 5
    assert links[0] == transfer
    assert {row["source_run_id"] for row in links if row["run_id"] == second} == {seed, flask}
    exported = client.get(f"/api/runs/{seed}/export?include=metadata")
    assert exported.status_code == 200, exported.text
    with ZipFile(BytesIO(exported.content)) as archive:
        recorded = json.loads(archive.read("run.json"))["seed_links"]
        assert recorded[0]["transferred_at"] == "2026-01-01T09:00:00Z"
        assert {row["run_id"] for row in recorded} == {seed, first, second}
    assert _edit(client, seed, remove=transfer["id"]).status_code == 200
    assert len(client.get("/api/seed-links").json()["links"]) == 4


def test_postgres_enforces_seed_ownership_and_acyclicity(responses):
    client, engine, *_ = responses
    _, (first, second, third), _ = _experiment_with_runs(client, engine, runs=3)
    foreign = uuid4()
    with Session(engine) as db:
        db.add(Run(id=foreign, workspace_id=COMPANY_HISTORY_ID, name="Private"))
        db.commit()

    def link(source, recipient):
        return SeedLink(
            id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, run_id=recipient, source_run_id=source
        )

    with Session(engine) as db:
        db.add_all([link(first, second), link(second, third)])
        db.commit()
    for source, recipient in [(foreign, first), (first, foreign), (third, first), (second, second)]:
        with Session(engine) as db:
            db.add(link(source, recipient))
            with pytest.raises(IntegrityError):
                db.commit()
    assert (
        _edit(
            client, first, add=[{"run_id": str(first), "source_run_id": str(foreign)}]
        ).status_code
        == 404
    )
    assert str(foreign) not in client.get("/api/seed-links").text


def test_seed_filter_distinguishes_sources_and_bank_lots(responses):
    client, engine, *_ = responses
    _, ids, _ = _experiment_with_runs(client, engine, runs=4)
    seed, first, second, third = map(str, ids)
    added = _edit(
        client,
        first,
        add=[
            {"run_id": first, "source_run_id": seed},
            {"run_id": second, "source_run_id": seed},
            {"run_id": second, "bank": "Vial", "lot": "9"},
            {"run_id": third, "bank": "Vial", "lot": "10"},
            *({"run_id": first, "bank": f"Bank {i:02}"} for i in range(51)),
        ],
    )
    assert added.status_code == 200, added.text
    facets = client.get("/api/runs/facets").json()["facets"]["seed_source"]["buckets"]
    assert len(facets) == 54
    assert facets[0]["label"] == "Bank 00 · lot not recorded"
    assert facets[50]["label"] == "Bank 50 · lot not recorded"
    assert facets[51]["count"] == 2
    children = client.get("/api/runs", params={"seed_source": seed}).json()
    assert {row["id"] for row in children["runs"]} == {first, second}
    vial = next(row for row in facets if row["label"] == "Vial · lot 10")
    recipients = client.get("/api/runs", params={"seed_source": vial["value"]}).json()
    assert [row["id"] for row in recipients["runs"]] == [third]


def test_repeated_paste_skips_identical_rows_and_reports_conflicts(responses):
    client, engine, *_ = responses
    _, ids, _ = _experiment_with_runs(client, engine)
    source, target = map(str, ids)
    row = {
        "run_id": target,
        "source_run_id": source,
        "volume_ml": 10,
        "transferred_at": "2026-03-01T10:00Z",
    }
    later = {**row, "transferred_at": "2026-03-01T11:00Z"}
    assert _edit(client, source, add=[row]).json()["added"] == 1
    duplicate = _edit(client, source, add=[row])
    assert duplicate.status_code == 409
    assert "same runs and time as a recorded transfer" in duplicate.json()["detail"]["message"]
    pasted = _edit(
        client,
        source,
        skip_existing=True,
        add=[{**row, "transferred_at": "2026-03-01T11:00+01:00"}, later],
    )
    assert pasted.status_code == 200, pasted.text
    assert pasted.json()["added"] == 1
    assert _edit(client, source, skip_existing=True, add=[row, later]).json()["added"] == 0
    assert [link["transferred_at"] for link in client.get("/api/seed-links").json()["links"]] == [
        "2026-03-01T10:00:00Z",
        "2026-03-01T11:00:00Z",
    ]
    conflict = _edit(
        client, target, skip_existing=True, add=[later, {**row, "volume_ml": 20}, later]
    )
    assert conflict.status_code == 409
    message = conflict.json()["detail"]["message"]
    assert "Row 2 has the same runs and time as a recorded transfer" in message
    assert "Row 3 has the same runs and time as row 1" in message


def test_untimed_transfers_with_different_volumes_ask_for_times(responses):
    client, engine, *_ = responses
    _, (source, target), _ = _experiment_with_runs(client, engine)
    pair = {"source_run_id": str(source), "run_id": str(target)}
    refused = _edit(
        client,
        source,
        skip_existing=True,
        add=[{**pair, "volume_ml": 10}, {**pair, "volume_ml": 20}],
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["message"] == (
        "Row 2 has the same runs and time as row 1. "
        "Add a time to each transfer, or remove the row if it is a repeat."
    )
    assert client.get("/api/seed-links").json()["links"] == []


def test_opposing_concurrent_seed_transfers_cannot_both_commit(responses):
    client, engine, *_ = responses
    _, (a, b), _ = _experiment_with_runs(client, engine)

    def reverse():
        with Session(engine) as db:
            db.add(
                SeedLink(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, source_run_id=b, run_id=a)
            )
            db.commit()

    with ThreadPoolExecutor(max_workers=1) as pool, Session(engine) as db:
        db.add(SeedLink(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, source_run_id=a, run_id=b))
        db.flush()
        pending = pool.submit(reverse)
        wait_for_blocked_session(db, completed=pending.done)
        db.commit()
        with pytest.raises(IntegrityError) as exc:
            pending.result(timeout=10)
        assert isinstance(exc.value.orig, CheckViolation)
        assert exc.value.orig.diag.constraint_name == "chk_seed_link_cycle"


def test_workspace_bundle_and_fixed_run_credential_show_only_permitted_links(delegated, tmp_path):
    client, _ = delegated
    _sign_in(client, ADMIN)
    source, target = str(SECOND_RUN), str(FIRST_RUN)
    result = client.post(
        f"/api/runs/{target}/seed-links",
        headers=keyed(HUMAN),
        json={
            "add": [{"source_run_id": source, "run_id": target, "volume_ml": 25}],
            "change_reason": "correction",
        },
    )
    assert result.status_code == 200, result.text
    exported = client.get("/api/workspace-export", headers=HUMAN)
    assert exported.status_code == 200, exported.text
    path = tmp_path / "linked.zip"
    path.write_bytes(exported.content)
    report = verify_workspace_bundle(path)
    assert report.ok, report.errors
    with ZipFile(path) as archive:
        for endpoint in (source, target):
            (link,) = json.loads(archive.read(f"runs/{endpoint}/run.json"))["seed_links"]
            assert (link["source_run_id"], link["run_id"], link["volume_ml"]) == (
                source,
                target,
                25,
            )
    secret, _ = _mint(
        client, scopes=["data:read", "export:read"], resource_mode="runs", run_ids=[target]
    )
    headers = _bearer(secret)
    detail = client.get(f"/api/runs/{target}", headers=headers)
    assert detail.status_code == 200 and source not in detail.text
    assert (
        client.get("/api/runs", params={"seed_source": source}, headers=headers).json()["total"]
        == 0
    )
    assert client.get("/api/seed-links", headers=headers).status_code == 403
    exported = client.get(f"/api/runs/{target}/export?include=metadata", headers=headers)
    assert exported.status_code == 200
    with ZipFile(BytesIO(exported.content)) as archive:
        assert source.encode() not in archive.read("run.json")


def test_archive_keeps_the_seed_link_but_refuses_edits(delegated):
    client, _ = delegated
    _sign_in(client, ADMIN)
    source, target = str(SECOND_RUN), str(FIRST_RUN)
    path = f"/api/runs/{target}/seed-links"
    added = client.post(
        path,
        headers=keyed(HUMAN),
        json={
            "add": [{"source_run_id": source, "run_id": target}],
            "change_reason": "correction",
        },
    )
    assert added.status_code == 200
    archived = client.delete(f"/api/runs/{source}?change_reason=cleanup", headers=keyed(HUMAN))
    assert archived.status_code == 200, archived.text
    (link,) = client.get("/api/seed-links", headers=HUMAN).json()["links"]
    refused = client.post(
        path, headers=keyed(HUMAN), json={"remove": link["id"], "change_reason": "cleanup"}
    )
    assert refused.status_code == 409
    assert "restore archived runs" in refused.json()["detail"]["message"]
