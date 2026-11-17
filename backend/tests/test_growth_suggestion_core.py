"""The growth suggestion stores nothing and does not reveal another workspace's run."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.db.database import SessionLocal
from app.models.domain import Run, Workspace
from tests.growth_suggestion_support import (
    DCW,
    GROWING,
    csv,
    prepare,
    seed_run,
    suggestion,
)

pytestmark = [pytest.mark.core, pytest.mark.integration]


def _stored(client, api_key, run_id):
    headers = {"X-Api-Key": api_key}
    analyses = client.get("/api/analysis-runs", params={"run_id": run_id}, headers=headers)
    run = client.get(f"/api/runs/{run_id}", headers=headers)
    assert analyses.status_code == 200, analyses.text
    assert run.status_code == 200, run.text
    return analyses.json(), run.json()["data_revision"]


def test_a_suggestion_stores_no_analysis_and_leaves_the_revision(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = prepare(monkeypatch, tmp_path)
    run_id = seed_run(client, api_key, csv(**{DCW: GROWING}))
    before = _stored(client, api_key, run_id)

    response = suggestion(client, api_key, run_id)

    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "suggested"
    assert response.json()["data_revision"] == before[1]
    assert _stored(client, api_key, run_id) == before
    assert before[0]["total"] == 0


def test_a_run_of_another_workspace_reads_as_not_found(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = prepare(monkeypatch, tmp_path)
    with SessionLocal() as db:
        workspace = Workspace(id=uuid4(), slug=f"other-{uuid4().hex[:8]}", name="Other lab")
        run = Run(id=uuid4(), workspace_id=workspace.id, name="Hidden", status="completed")
        db.add(workspace)
        db.flush()
        db.add(run)
        db.commit()
        hidden = str(run.id)

    responses = [suggestion(client, api_key, run_id) for run_id in (hidden, str(uuid4()))]

    assert [response.status_code for response in responses] == [404, 404]
    assert responses[0].json() == responses[1].json() == {"detail": {"code": "not_found"}}
