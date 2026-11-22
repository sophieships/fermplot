"""Starter templates: complete bindings, one aggregate budget, all-or-nothing instantiate."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    Artifact,
    ArtifactDependency,
    ArtifactMaterialization,
    ArtifactVersion,
    Board,
    BoardCitation,
    BoardItem,
)
from app.schemas.scientific_queries import QueryRefusal
from app.services import artifact_templates as templates
from app.services import starter_templates
from app.services.scientific_queries import QueryRefused
from tests.artifact_fixtures import (
    _timeseries_spec,
    series_study as series_study,
    artifact_study as artifact_study,
)

pytestmark = pytest.mark.integration

COMPARISON = "run-comparison:v1"
REVIEW = "study-response-review:v1"
DOCUMENT = "study-review-document:v1"


def _counts(engine):
    with Session(engine) as db:
        return tuple(
            db.query(model).count()
            for model in (
                Artifact,
                ArtifactVersion,
                ArtifactMaterialization,
                ArtifactDependency,
                Board,
                BoardItem,
                BoardCitation,
            )
        )


def _comparison_bindings(study, **overrides):
    return {
        "run_ids": [str(run_id) for run_id in study.run_ids],
        "metric_id": str(study.catalogue["metric_id"]),
        "title": "Titer review",
        "narrative": "The treatment block ran higher than the control.",
        **overrides,
    }


def _review_bindings(study, **overrides):
    return {
        "experiment_id": str(study.experiment_id),
        "run_ids": [str(run_id) for run_id in study.run_ids],
        "response_id": str(study.response_id),
        "title": "Response review",
        "narrative": "Every planned unit reported a mean.",
        **overrides,
    }


def _preview(study, key, bindings):
    return study.client.post(f"/api/templates/{key}/preview", json={"bindings": bindings})


def _instantiate(study, key, bindings, *, idempotency_key=None):
    return study.client.post(
        f"/api/templates/{key}/instantiate",
        headers={"Idempotency-Key": idempotency_key or str(uuid4())},
        json={"bindings": bindings},
    )


def _board(study, board_id):
    read = study.client.get(f"/api/boards/{board_id}")
    assert read.status_code == 200, read.text
    return read.json()


def test_templates_publish_typed_slots_and_carry_no_private_identity(artifact_study):
    listed = artifact_study.client.get("/api/templates")
    assert listed.status_code == 200, listed.text
    assert listed.headers["Cache-Control"] == "private, no-store"
    entries = {entry["key"]: entry for entry in listed.json()["templates"]}
    assert set(entries) == {COMPARISON, REVIEW, DOCUMENT}

    for template in starter_templates.TEMPLATES:
        entry = entries[template.key]
        assert entry["hash"] == template.hash
        assert entry["version"] == 1
        assert entry["mode"] == "document"
        assert {slot["slot_type"] for slot in entry["slots"]} <= {
            "run_ids",
            "acquisition_ids",
            "metric_id",
            "experiment_id",
            "response_id",
            "title",
            "text",
        }
        rendered = str(template.definition())
        for identity in (*artifact_study.run_ids, artifact_study.experiment_id, artifact_study.response_id):
            assert str(identity) not in rendered

    one = artifact_study.client.get(f"/api/templates/{COMPARISON}")
    assert one.status_code == 200, one.text
    assert one.json() == entries[COMPARISON]
    assert [item["item_key"] for item in one.json()["items"]] == ["comparison", "narrative"]
    assert one.json()["items"][1]["cites"] == ["comparison"]

    missing = artifact_study.client.get("/api/templates/no-such-template:v1")
    assert missing.status_code == 404
    assert missing.json()["detail"] == {"code": "not_found"}


def test_a_template_preview_writes_nothing_and_reports_every_item(artifact_study):
    before = _counts(artifact_study.engine)
    preview = _preview(artifact_study, DOCUMENT, {**_comparison_bindings(artifact_study),
                                         "experiment_id": str(artifact_study.experiment_id)})
    assert preview.status_code == 200, preview.text
    assert preview.headers["Cache-Control"] == "private, no-store"
    assert _counts(artifact_study.engine) == before

    body = preview.json()
    assert body["key"] == DOCUMENT
    assert [item["item_key"] for item in body["items"]] == [
        "comparison",
        "response_table",
        "narrative",
    ]
    comparison, table, narrative = body["items"]
    assert comparison["payload"]["kind"] == "timeseries:v1"
    assert comparison["title"] == "Titer review: comparison"
    assert table["payload"]["kind"] == "response_table:v1"
    assert narrative["payload"] is None
    assert narrative["definition_hash"] is None
    assert narrative["cites"] == ["comparison", "response_table"]
    assert body["total_payload_bytes"] == sum(item["payload_bytes"] for item in body["items"])
    assert body["total_retained_points"] == comparison["payload"]["retained_point_count"]


def test_one_aggregate_budget_covers_every_item_and_refuses_the_whole_preview(
    artifact_study, monkeypatch
):
    bindings = {**_comparison_bindings(artifact_study), "experiment_id": str(artifact_study.experiment_id)}
    admitted = _preview(artifact_study, DOCUMENT, bindings)
    assert admitted.status_code == 200, admitted.text
    items = admitted.json()["items"]
    first = items[0]["payload_bytes"]
    total = admitted.json()["total_payload_bytes"]
    assert total > first

    monkeypatch.setattr(templates, "AGGREGATE_PAYLOAD_BYTES", first)
    before = _counts(artifact_study.engine)
    refused = _preview(artifact_study, DOCUMENT, bindings)
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "template_budget_exceeded"
    assert detail["limit"] == "payload_bytes"
    assert detail["allowed"] == first
    assert detail["requested"] > first
    assert _counts(artifact_study.engine) == before

    monkeypatch.setattr(templates, "AGGREGATE_PAYLOAD_BYTES", first + items[2]["payload_bytes"])
    single = _preview(artifact_study, COMPARISON, _comparison_bindings(artifact_study))
    assert single.status_code == 200, single.text
    assert single.json()["items"][0]["payload_bytes"] == first


def test_incomplete_or_undeclared_bindings_refuse_the_whole_template(artifact_study):
    before = _counts(artifact_study.engine)
    incomplete = _instantiate(
        artifact_study, COMPARISON, {k: v for k, v in _comparison_bindings(artifact_study).items() if k != "metric_id"}
    )
    assert incomplete.status_code == 422, incomplete.text
    assert incomplete.json()["detail"]["code"] == "template_binding_incomplete"
    assert incomplete.json()["detail"]["slots"] == ["metric_id"]

    undeclared = _instantiate(
        artifact_study, COMPARISON, {**_comparison_bindings(artifact_study), "response_id": str(artifact_study.response_id)}
    )
    assert undeclared.status_code == 422, undeclared.text
    assert undeclared.json()["detail"]["code"] == "template_slot_unknown"

    too_few = _instantiate(
        artifact_study, COMPARISON, {**_comparison_bindings(artifact_study), "run_ids": [str(artifact_study.run_ids[0])]}
    )
    assert too_few.status_code == 422, too_few.text
    assert too_few.json()["detail"]["code"] == "template_slot_too_small"
    assert _counts(artifact_study.engine) == before


def test_a_foreign_binding_leaves_no_partial_board_or_artifact(artifact_study):
    before = _counts(artifact_study.engine)
    foreign_run = _instantiate(
        artifact_study,
        COMPARISON,
        {**_comparison_bindings(artifact_study), "run_ids": [str(artifact_study.run_ids[0]), str(uuid4())]},
    )
    assert foreign_run.status_code == 404, foreign_run.text
    assert foreign_run.json()["detail"] == {"code": "not_found"}
    assert _counts(artifact_study.engine) == before

    foreign_response = _instantiate(
        artifact_study, REVIEW, {**_review_bindings(artifact_study), "response_id": str(uuid4())}
    )
    assert foreign_response.status_code == 422, foreign_response.text
    assert foreign_response.json()["detail"]["code"] == "artifact_response_not_selected"
    assert _counts(artifact_study.engine) == before


def test_instantiate_publishes_the_whole_board_once_per_key(artifact_study):
    key = f"template-{uuid4()}"
    bindings = _review_bindings(artifact_study)
    created = _instantiate(artifact_study, REVIEW, bindings, idempotency_key=key)
    assert created.status_code == 201, created.text
    board_id = created.json()["result"]["id"]
    assert created.headers["Location"] == f"/api/boards/{board_id}"

    replay = _instantiate(artifact_study, REVIEW, bindings, idempotency_key=key)
    assert replay.status_code == 201, replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["result"]["id"] == board_id
    with Session(artifact_study.engine) as db:
        assert db.query(Board).count() == 1
        assert db.query(Artifact).count() == 3

    detail = _board(artifact_study, board_id)
    template = next(entry for entry in starter_templates.TEMPLATES if entry.key == REVIEW)
    assert detail["board"]["title"] == "Response review"
    assert detail["board"]["mode"] == "document"
    assert detail["board"]["template"] == {
        "key": REVIEW,
        "version": 1,
        "hash": template.hash,
        "slot": None,
    }
    assert detail["board"]["template_bindings"] == bindings
    assert [item["item_key"] for item in detail["items"]] == [
        "response_table",
        "indicator",
        "narrative",
    ]
    for item in detail["items"]:
        assert item["origin"] == "template"
        assert item["template"]["key"] == REVIEW
        assert item["template"]["slot"] == item["item_key"]
        assert item["binding"] == "current"
        assert item["freshness"]["data_state"] == "fresh"
    narrative = detail["items"][2]
    assert [citation["evidence_item_key"] for citation in narrative["citations"]] == [
        "response_table",
        "indicator",
    ]
    assert all(citation["state"] == "current" for citation in narrative["citations"])

    saved = artifact_study.client.get(
        f"/api/artifacts/{narrative['artifact_id']}"
    ).json()["head_materialization"]["payload"]
    assert {entry["materialization_id"] for entry in saved["citations"]} == {
        citation["materialization_id"] for citation in narrative["citations"]
    }
    assert saved["blocks"][0]["content"][0]["value"] == bindings["narrative"]


def test_detaching_a_generated_item_keeps_its_template_provenance(series_study):
    created = _instantiate(series_study, COMPARISON, _comparison_bindings(series_study))
    assert created.status_code == 201, created.text
    board_id = created.json()["result"]["id"]
    detail = _board(series_study, board_id)
    comparison, narrative = detail["items"]

    detached = series_study.client.put(
        f"/api/boards/{board_id}",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": series_study.client.get(f"/api/boards/{board_id}").headers["ETag"],
        },
        json={
            "title": "Titer review",
            "mode": "document",
            "items": [
                {
                    "item_key": "comparison",
                    "artifact_id": comparison["artifact_id"],
                    "caption": "Detached comparison",
                    "detached": True,
                },
                {
                    "item_key": "narrative",
                    "artifact_id": narrative["artifact_id"],
                    "citations": [
                        {
                            "evidence_item_key": "comparison",
                            "materialization_id": comparison["materialization_id"],
                        }
                    ],
                },
            ],
        },
    )
    assert detached.status_code == 200, detached.text
    after = _board(series_study, board_id)["items"][0]
    assert after["origin"] == "detached"
    assert after["id"] == comparison["id"]
    assert after["template"] == comparison["template"]
    assert after["caption"] == "Detached comparison"


def test_a_failure_inside_the_command_publishes_no_part_of_the_board(series_study, monkeypatch):
    from app.services import boards as board_service

    before = _counts(series_study.engine)

    def refuse(*args, **kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(board_service, "log_event", refuse)
    with pytest.raises(RuntimeError):
        _instantiate(series_study, COMPARISON, _comparison_bindings(series_study))
    monkeypatch.undo()
    assert _counts(series_study.engine) == before


def _twin_comparison(monkeypatch):
    """Register a three-item template whose first two items read the same series twice."""
    base = next(entry for entry in starter_templates.TEMPLATES if entry.key == COMPARISON)
    comparison, narrative = base.items
    synthetic = starter_templates.StarterTemplate(
        key="twin-comparison:v1",
        version=1,
        title="Twin comparison",
        description="Two run comparisons and one narrative written against both.",
        mode="document",
        slots=base.slots,
        items=(
            comparison,
            starter_templates.TemplateItem(
                "second", comparison.kind, comparison.title, comparison.spec
            ),
            starter_templates.TemplateItem(
                narrative.item_key,
                narrative.kind,
                narrative.title,
                narrative.spec,
                cites=("comparison", "second"),
            ),
        ),
    )
    monkeypatch.setitem(starter_templates._BY_KEY, synthetic.key, synthetic)
    return synthetic.key


def _counted_preparation(monkeypatch):
    """Count how many items a template actually prepared."""
    prepared: list = []
    original = templates.prepare_artifact

    def count(*arguments, **keywords):
        prepared.append(arguments[2].title)
        return original(*arguments, **keywords)

    monkeypatch.setattr(templates, "prepare_artifact", count)
    return prepared


def test_a_later_item_over_the_allowance_prepares_none_of_the_template(series_study, monkeypatch):
    estimate = series_study.client.post(
        "/api/scientific-queries/estimate", json=_timeseries_spec(series_study)["query"]
    )
    assert estimate.status_code == 200, estimate.text
    projected = estimate.json()["series"]["projected_retained_points"]
    assert projected > 0

    key = _twin_comparison(monkeypatch)
    admitted = _preview(series_study, key, _comparison_bindings(series_study))
    assert admitted.status_code == 200, admitted.text
    assert [item["item_key"] for item in admitted.json()["items"]] == [
        "comparison",
        "second",
        "narrative",
    ]

    monkeypatch.setattr(templates, "AGGREGATE_RETAINED_POINTS", projected)
    prepared = _counted_preparation(monkeypatch)
    before = _counts(series_study.engine)
    refused = _preview(series_study, key, _comparison_bindings(series_study))
    assert prepared == []
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "template_budget_exceeded",
        "limit": "retained_points",
        "item_key": "second",
        "requested": 2 * projected,
        "allowed": projected,
    }
    assert _counts(series_study.engine) == before


def test_the_shared_deadline_refuses_the_whole_template(artifact_study, monkeypatch):
    monkeypatch.setattr(templates, "AGGREGATE_SECONDS", 0)
    prepared = _counted_preparation(monkeypatch)
    before = _counts(artifact_study.engine)
    refused = _preview(
        artifact_study,
        DOCUMENT,
        {**_comparison_bindings(artifact_study), "experiment_id": str(artifact_study.experiment_id)},
    )
    assert refused.status_code == 503, refused.text
    assert refused.json()["detail"] == {"code": "template_deadline_exceeded"}
    assert refused.headers["Retry-After"] == "1"
    assert refused.headers["Cache-Control"] == "private, no-store"
    assert prepared == []
    assert _counts(artifact_study.engine) == before


def test_a_replay_and_a_closed_capability_prepare_nothing(artifact_study, monkeypatch):
    key = f"template-{uuid4()}"
    bindings = _review_bindings(artifact_study)
    created = _instantiate(artifact_study, REVIEW, bindings, idempotency_key=key)
    assert created.status_code == 201, created.text

    prepared = _counted_preparation(monkeypatch)
    replay = _instantiate(artifact_study, REVIEW, bindings, idempotency_key=key)
    assert prepared == []
    assert replay.status_code == 201, replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json() == created.json()

    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "false")
    refused = _instantiate(artifact_study, COMPARISON, _comparison_bindings(artifact_study))
    assert prepared == []
    assert refused.status_code == 404, refused.text
    assert refused.json()["detail"]["capability"] == "artifacts"


def _agent_principal(study, api_client):
    """Authenticate as a service principal holding a delegated key, not a human session."""
    from app.models.domain import Role, ServicePrincipal, WorkspaceMembership
    from app.schemas.auth import Principal, WorkspaceAccess

    agent_id = uuid4()
    with Session(study.engine) as db:
        db.add(ServicePrincipal(id=agent_id, name="Bench agent", api_key_hash="a" * 64))
        db.flush()
        db.add(
            WorkspaceMembership(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                service_principal_id=agent_id,
                role_id=db.query(Role.id).filter(Role.name == "technician").scalar(),
            )
        )
        db.commit()
    agent = Principal(
        id=agent_id,
        display_name="Bench agent",
        principal_type="service",
        roles=["technician"],
        credential_type="api_key",
        api_key_hash="a" * 64,
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID,
            slug="development-sandbox",
            name="Sandbox",
            role="technician",
        ),
    )
    api_client(principal=agent, client=study.client)
    return agent


def test_a_delegated_agent_drafts_a_template_board_and_edits_it(series_study, api_client):
    _agent_principal(series_study, api_client)
    created = _instantiate(series_study, COMPARISON, _comparison_bindings(series_study))
    assert created.status_code == 201, created.text
    board_id = created.json()["result"]["id"]

    detail = _board(series_study, board_id)
    assert detail["board"]["authorship"] == "agent"
    assert detail["board"]["creator"]["credential_kind"] == "api_key"
    assert detail["board"]["creator"]["principal_type"] == "service"
    assert [item["authorship"] for item in detail["items"]] == ["agent", "agent"]

    comparison, narrative = detail["items"]
    edited = series_study.client.put(
        f"/api/boards/{board_id}",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": series_study.client.get(f"/api/boards/{board_id}").headers["ETag"],
        },
        json={
            "title": "Agent draft",
            "mode": "document",
            "items": [
                {
                    "item_key": "comparison",
                    "artifact_id": comparison["artifact_id"],
                    "caption": "Reviewed by the agent",
                },
                {
                    "item_key": "narrative",
                    "artifact_id": narrative["artifact_id"],
                    "citations": [
                        {
                            "evidence_item_key": "comparison",
                            "materialization_id": comparison["materialization_id"],
                        }
                    ],
                },
            ],
        },
    )
    assert edited.status_code == 200, edited.text
    after = _board(series_study, board_id)
    assert after["board"]["title"] == "Agent draft"
    assert after["board"]["record_revision"] == 2
    assert after["items"][0]["caption"] == "Reviewed by the agent"
    assert after["items"][0]["authorship"] == "agent"


def test_a_refused_bounded_read_answers_the_refusal_not_an_internal_error(series_study, monkeypatch):
    """A template prepares through the bounded services and refuses the way they do."""

    def refuse(*_args, **_kwargs):
        raise QueryRefused(
            [QueryRefusal(limit="series_retained_points", requested=9, allowed=1)]
        )

    monkeypatch.setattr(templates, "estimate_series", refuse)
    preview = _preview(series_study, COMPARISON, _comparison_bindings(series_study))
    monkeypatch.undo()
    assert preview.status_code == 422, preview.text
    assert preview.json()["detail"]["code"] == "scientific_query_refused"
    assert preview.json()["detail"]["refusals"] == [
        {"limit": "series_retained_points", "requested": 9, "allowed": 1}
    ]
    assert preview.headers["Cache-Control"] == "private, no-store"
