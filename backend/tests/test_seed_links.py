import json
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import Run, SeedLink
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
    links = client.get("/api/seed-links").json()["links"]
    assert len(links) == 5
    transfer = next(row for row in links if row["run_id"] == seed)
    assert transfer["transferred_at"] == "2026-01-01T09:00:00Z"
    assert transfer["volume_ml"] == 5
    assert {row["source_run_id"] for row in links if row["run_id"] == second} == {seed, flask}
    exported = client.get(f"/api/runs/{seed}/export?include=metadata")
    assert exported.status_code == 200, exported.text
    with ZipFile(BytesIO(exported.content)) as archive:
        recorded = json.loads(archive.read("run.json"))["seed_links"]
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
        ],
    )
    assert added.status_code == 200, added.text
    facets = client.get("/api/runs/facets").json()["facets"]["seed_source"]["buckets"]
    assert facets[0]["count"] == 2
    children = client.get("/api/runs", params={"seed_source": seed}).json()
    assert {row["id"] for row in children["runs"]} == {first, second}
    vial = next(row for row in facets if row["label"] == "Vial · lot 10")
    recipients = client.get("/api/runs", params={"seed_source": vial["value"]}).json()
    assert [row["id"] for row in recipients["runs"]] == [third]
