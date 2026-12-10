"""The demo board author against the real artifact, board and template endpoints."""

from datetime import timedelta
from uuid import uuid4

import pytest

from app.db import author_demo_boards
from app.db.author_demo_boards import apply_plan, verify
from app.db.demo_board_plan import plan_workspace
from app.db.study_api import Journal
from tests.artifact_fixtures import (
    ORIGIN,
    _put,
    claim_materialization,
    materialize,
    prepare_artifact_study,
)
from tests.artifact_fixtures import (
    artifact_study as artifact_study,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)
from tests.demo_board_fixtures import ClientApi

pytestmark = pytest.mark.integration

BOUNDS = (2, 12)


class ArtifactWorkerApi(ClientApi):
    """Run queued artifact jobs when the author reads their status."""

    def __init__(self, client, engine):
        super().__init__(client)
        self.engine = engine
        self.pending_jobs = False

    def request(self, method, path, *, body=None, headers=None):
        data = super().request(method, path, body=body, headers=headers)
        if path.startswith("/api/artifact-materialization-requests/"):
            assert data is not None
            if data["state"] == "queued":
                claim = claim_materialization(self.engine)
                assert claim is not None
                assert materialize(claim, self.engine) is None
        return data


def test_the_author_publishes_rendered_artifacts_and_boards_once(
    artifact_study, tmp_path, monkeypatch
):
    monkeypatch.setattr(author_demo_boards.time, "sleep", lambda seconds: None)
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    api = ArtifactWorkerApi(artifact_study.client, artifact_study.engine)
    plan = plan_workspace(api, BOUNDS)
    assert plan["lead"]["metrics"] == ["synthetic_artifact_titer"]

    with pytest.raises(RuntimeError, match="artifact lead-overlay"):
        verify(api, plan, BOUNDS)

    created = apply_plan(api, plan, Journal(tmp_path / "first.json", {"plan_digest": "d"}))
    replayed = apply_plan(api, plan, Journal(tmp_path / "second.json", {"plan_digest": "d"}))

    assert replayed == created
    assert verify(api, plan, BOUNDS) == {
        "artifacts": 6,
        "boards": 2,
        "lead_overlay": created["artifacts"]["lead-overlay"],
    }
    client = artifact_study.client
    kinds = [row["kind"] for row in client.get("/api/artifacts?limit=100").json()["items"]]
    assert sorted(kinds) == sorted(
        ["timeseries:v1", "response_table:v1", "response_table:v1", "markdown:v1", "markdown:v1"]
        + ["kpi:v1"] * 4
    )
    board = client.get(f"/api/boards/{created['boards']['lead-review']}").json()
    assert [(item["item_key"], item["layout"]["width"]) for item in board["items"]] == [
        ("notes", "full"),
        ("overlay", "full"),
        ("kpi-mean", "full"),
        ("kpi-maximum", "full"),
        ("kpi-minimum", "full"),
        ("responses", "full"),
    ]
    notes = board["items"][0]
    assert [(c["evidence_item_key"], c["state"]) for c in notes["citations"]] == [
        ("overlay", "current"),
        ("responses", "current"),
    ]
    (report,) = client.get("/api/report-publications").json()["items"]
    assert (report["board_id"], report["title"]) == (
        created["boards"]["lead-review"],
        board["board"]["title"],
    )
    overlay = client.get(f"/api/artifacts/{created['artifacts']['lead-overlay']}").json()
    assert len(overlay["head_materialization"]["payload"]["series"]) == 2
    review = client.get(f"/api/boards/{created['boards']['study-review']}").json()
    assert review["board"]["template"]["key"] == "study-response-review:v4"


def test_a_designed_study_gets_a_grouped_table_and_an_anchored_overlay(
    series_study, tmp_path, monkeypatch
):
    monkeypatch.setattr(author_demo_boards.time, "sleep", lambda seconds: None)
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    client, experiment_id = series_study.client, series_study.experiment_id
    path = f"/api/experiments/{experiment_id}"
    factors = _put(
        client,
        experiment_id,
        "factors",
        {
            "factors": [
                {"name": "Medium", "kind": "categorical", "position": 1, "levels": ["A", "B"]}
            ]
        },
    )
    assert factors.status_code == 200, factors.text
    factor_id = client.get(path + "/factors").json()["factors"][0]["id"]
    units = client.get(path + "/design-units").json()["units"]
    conditions = _put(
        client,
        experiment_id,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": factor_id,
                    "kind": "planned",
                    "value_categorical": level,
                }
                for unit, level in zip(units, ("A", "B"), strict=True)
            ]
        },
    )
    assert conditions.status_code == 200, conditions.text
    for run_id in series_study.run_ids:
        event = client.post(
            f"/api/runs/{run_id}/events",
            headers={"Idempotency-Key": str(uuid4())},
            json={
                "event_type": "induction",
                "event_ts_utc": (ORIGIN + timedelta(hours=1)).isoformat(),
            },
        )
        assert event.status_code == 201, event.text
    prepare_artifact_study(series_study, tmp_path)
    api = ArtifactWorkerApi(client, series_study.engine)

    plan = plan_workspace(api, BOUNDS)
    assert plan["lead"]["alignment"] == {"event_anchor": "induction"}
    created = apply_plan(api, plan, Journal(tmp_path / "journal.json", {"plan_digest": "d"}))
    verify(api, plan, BOUNDS)

    table = client.get(f"/api/artifacts/{created['artifacts']['lead-responses']}").json()
    matrix = table["head_materialization"]["payload"]["matrix"]
    assert [group["total_runs"] for group in matrix["treatment_groups"]] == [1, 1]
    aligned = client.get(f"/api/artifacts/{created['artifacts']['aligned-overlay']}").json()
    series = aligned["head_materialization"]["payload"]["series"]
    assert {entry["anchor_event_type"] for entry in series} == {"induction"}
    board = client.get(f"/api/boards/{created['boards']['lead-review']}").json()
    assert "aligned" in [item["item_key"] for item in board["items"]]
