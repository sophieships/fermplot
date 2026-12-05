"""Artifact kinds, immutability across versioning, dedup, races and freshness."""

import hashlib
from datetime import datetime, timezone
from threading import Event, Thread
from time import sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import cast, create_engine, delete, event, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.digests import (
    ARTIFACT_V1,
    canonical_bytes,
    canonical_object,
    payload_digest,
    short_fingerprint,
)
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
    WORKSPACE_ADMIN_USER_ID,
)
from app.models.domain import (
    Artifact,
    ArtifactDependency,
    ArtifactMaterialization,
    ArtifactVersion,
    DelegatedCredential,
    ExperimentResponseResult,
    Run,
    ScientificPreparationAdmission,
)
from app.schemas.auth import DelegatedGrant, Principal, WorkspaceAccess
from app.services.run_data_revisions import bump_run_data_revisions
from tests.artifact_fixtures import (
    _create,
    _created_artifact,
    _detail,
    _kpi_spec,
    _markdown_spec,
    _table_spec,
    _timeseries_spec,
)
from tests.artifact_fixtures import (
    artifact_study as artifact_study,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration

OBSERVATION_TABLES = (
    "measurement_channels",
    "measurements",
    "measurements_raw",
    "measurements_normalized",
    "assay_results",
)


def test_every_kind_survives_create_version_refresh_and_archive_unchanged(artifact_study):
    identities = {}
    for name, spec in (
        ("timeseries", _timeseries_spec(artifact_study)),
        ("table", _table_spec(artifact_study)),
        ("kpi", _kpi_spec(artifact_study)),
    ):
        identities[name] = _created_artifact(artifact_study, spec)
    chart = _detail(artifact_study, identities["timeseries"])
    narrative_id = _created_artifact(
        artifact_study, _markdown_spec(chart["head_materialization"]["id"])
    )
    identities["markdown"] = narrative_id

    frozen = {}
    for name, artifact_id in identities.items():
        detail = _detail(artifact_study, artifact_id)
        head = detail["head_materialization"]
        assert detail["artifact"]["version_count"] == 1
        assert detail["artifact"]["freshness"]["data_state"] == "fresh"
        assert detail["artifact"]["freshness"]["definition_state"] == "current"
        assert detail["artifact"]["freshness"]["render_state"] == "supported"
        frozen[name] = (head["id"], head["payload_hash"], head["payload"])

    versioned = artifact_study.client.post(
        f"/api/artifacts/{identities['timeseries']}/versions",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": artifact_study.etag(identities["timeseries"]),
        },
        json={"spec": _timeseries_spec(artifact_study, point_budget=4)},
    )
    assert versioned.status_code == 200, versioned.text
    after = _detail(artifact_study, identities["timeseries"])
    assert after["artifact"]["version_count"] == 2
    assert after["head_materialization"]["id"] != frozen["timeseries"][0]

    original = artifact_study.client.get(
        f"/api/artifact-materializations/{frozen['timeseries'][0]}"
    )
    assert original.status_code == 200, original.text
    assert original.json()["payload_hash"] == frozen["timeseries"][1]
    assert original.json()["payload"] == frozen["timeseries"][2]
    assert original.json()["freshness"]["definition_state"] == "older_version"

    refreshed = artifact_study.client.post(
        f"/api/artifacts/{identities['kpi']}/refresh",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": artifact_study.etag(identities["kpi"]),
        },
        json={"preparation": "inline"},
    )
    assert refreshed.status_code == 200, refreshed.text
    reused = _detail(artifact_study, identities["kpi"])["head_materialization"]
    assert reused["id"] == frozen["kpi"][0]
    assert reused["payload_hash"] == frozen["kpi"][1]

    for name, artifact_id in identities.items():
        archived = artifact_study.client.post(
            f"/api/artifacts/{artifact_id}/archive",
            headers={"Idempotency-Key": str(uuid4()), "If-Match": artifact_study.etag(artifact_id)},
        )
        assert archived.status_code == 200, archived.text
        detail = _detail(artifact_study, artifact_id)
        assert detail["artifact"]["state"] == "archived"
        head = artifact_study.client.get(f"/api/artifact-materializations/{frozen[name][0]}").json()
        assert (head["payload_hash"], head["payload"]) == frozen[name][1:]


def test_the_listing_counts_what_each_head_definition_covers(artifact_study):
    runs = len(artifact_study.run_ids)
    chart_id = _created_artifact(artifact_study, _timeseries_spec(artifact_study))
    table_id = _created_artifact(artifact_study, _table_spec(artifact_study))
    kpi_id = _created_artifact(artifact_study, _kpi_spec(artifact_study))
    cited = _detail(artifact_study, chart_id)["head_materialization"]["id"]
    narrative_id = _created_artifact(artifact_study, _markdown_spec(cited))

    listed = artifact_study.client.get("/api/artifacts", params={"limit": 100})
    assert listed.status_code == 200, listed.text
    scopes = {UUID(item["id"]): item["scope"] for item in listed.json()["items"]}
    assert scopes[chart_id] == {
        "run_count": runs,
        "metric_count": 1,
        "response_count": None,
        "citation_count": None,
    }
    assert scopes[table_id] == {
        "run_count": runs,
        "metric_count": None,
        "response_count": None,
        "citation_count": None,
    }
    assert scopes[kpi_id] == {
        "run_count": runs,
        "metric_count": None,
        "response_count": 1,
        "citation_count": None,
    }
    assert scopes[narrative_id] == {
        "run_count": None,
        "metric_count": None,
        "response_count": None,
        "citation_count": 1,
    }
    assert _detail(artifact_study, kpi_id)["artifact"]["scope"] == scopes[kpi_id]


@pytest.mark.core
def test_table_and_kpi_kinds_never_read_an_observation_table(artifact_study):
    from app.db import database as database_module

    touched = []

    def record(conn, cursor, statement, parameters, context, executemany):
        lowered = statement.lower()
        for table in OBSERVATION_TABLES:
            if f" {table}" in lowered or f'"{table}"' in lowered:
                touched.append(table)

    event.listen(database_module.engine, "before_cursor_execute", record)
    try:
        # Positive control: the trap listens on the engine the API actually uses, so an
        # empty list below is evidence rather than a matcher that never fired.
        _created_artifact(artifact_study, _timeseries_spec(artifact_study))
        assert "measurement_channels" in touched
        touched.clear()
        table_id = _created_artifact(artifact_study, _table_spec(artifact_study))
        kpi_id = _created_artifact(artifact_study, _kpi_spec(artifact_study))
    finally:
        event.remove(database_module.engine, "before_cursor_execute", record)
    assert touched == [], touched
    assert (
        _detail(artifact_study, table_id)["head_materialization"]["payload"]["kind"]
        == "response_table:v1"
    )
    kpi = _detail(artifact_study, kpi_id)["head_materialization"]["payload"]
    assert kpi["statistic"] == "mean"
    assert len(kpi["contributors"]) == kpi["eligible_count"]
    assert kpi["value"] == pytest.approx(
        sum(item["value"] for item in kpi["contributors"]) / len(kpi["contributors"])
    )


def test_kpi_pins_every_contributing_scalar_as_a_relational_edge(artifact_study):
    kpi_id = _created_artifact(artifact_study, _kpi_spec(artifact_study))
    detail = _detail(artifact_study, kpi_id)
    payload = detail["head_materialization"]["payload"]
    edges = detail["head_materialization"]["input_manifest"]["dependencies"]
    results = {
        edge["analysis_result_id"] for edge in edges if edge["edge_kind"] == "response_result"
    }
    assert results == {item["analysis_result_id"] for item in payload["contributors"]}
    assert any(edge["edge_kind"] == "experiment" for edge in edges)
    for edge in edges:
        if edge["edge_kind"] == "response_result":
            assert edge["scientific_input_manifest_id"] is not None
            assert edge["spec_version_id"] is not None


def test_a_refresh_after_a_source_edit_pins_a_new_input_vector(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    before = _detail(series_study, artifact_id)["head_materialization"]
    with Session(series_study.engine) as db:
        bump_run_data_revisions(
            db, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[series_study.run_ids[0]]
        )
        db.commit()

    refreshed = series_study.client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(artifact_id)},
        json={"preparation": "inline"},
    )

    assert refreshed.status_code == 200, refreshed.text
    after = _detail(series_study, artifact_id)["head_materialization"]
    assert after["id"] != before["id"]
    assert after["input_vector_hash"] != before["input_vector_hash"]


@pytest.mark.parametrize(
    "change",
    ["renderer_build = 'artifact-payload-0'", "payload = payload - 'series'"],
    ids=["retired-build", "invalid-payload"],
)
def test_stored_evidence_the_renderer_cannot_read_is_reported_unsupported(
    series_study, guarded_database, change
):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = UUID(_detail(series_study, artifact_id)["head_materialization"]["id"])
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with owner.begin() as connection:
            connection.execute(text("ALTER TABLE artifact_materializations DISABLE TRIGGER USER"))
            connection.execute(
                text(f"UPDATE artifact_materializations SET {change} WHERE id = :id"), {"id": head}
            )
            connection.execute(text("ALTER TABLE artifact_materializations ENABLE TRIGGER USER"))
    finally:
        owner.dispose()

    detail = _detail(series_study, artifact_id)
    assert detail["artifact"]["freshness"]["render_state"] == "unsupported"


def test_a_source_edit_between_preparation_and_publication_is_refused(series_study, monkeypatch):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    from app.services import artifacts as service

    original = service.prepare

    def edit_after_preparing(actor, spec):
        prepared = original(actor, spec)
        with Session(series_study.engine) as db:
            bump_run_data_revisions(
                db, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[series_study.run_ids[0]]
            )
            db.commit()
        return prepared

    monkeypatch.setattr(service, "prepare", edit_after_preparing)
    refused = series_study.client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(artifact_id)},
        json={"preparation": "inline"},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "inputs_changed"
    assert refused.headers["Retry-After"] == "1"
    assert refused.headers["Cache-Control"] == "private, no-store"
    monkeypatch.undo()
    with Session(series_study.engine) as db:
        assert db.query(ArtifactMaterialization).filter_by(artifact_id=artifact_id).count() == 1
    stale = _detail(series_study, artifact_id)
    assert stale["artifact"]["freshness"]["data_state"] == "stale"
    assert stale["artifact"]["freshness"]["reasons"] == ["run_changed"]


def test_archiving_a_pinned_run_makes_evidence_unavailable_but_still_readable(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    materialization_id = _detail(series_study, artifact_id)["head_materialization"]["id"]
    with Session(series_study.engine) as db:
        run = db.get(Run, series_study.run_ids[0])
        run.status = "archived"
        db.commit()
    detail = _detail(series_study, artifact_id)
    assert detail["artifact"]["freshness"]["data_state"] == "unavailable"
    assert "run_archived" in detail["artifact"]["freshness"]["reasons"]
    saved = series_study.client.get(f"/api/artifact-materializations/{materialization_id}")
    assert saved.status_code == 200
    assert saved.json()["payload"]["kind"] == "timeseries:v1"


def test_markdown_rejects_markup_remote_assets_and_unknown_citations(series_study):
    for blocks in (
        [{"type": "html", "value": "<script>alert(1)</script>"}],
        [
            {
                "type": "paragraph",
                "content": [{"type": "image", "src": "https://example.test/a.png"}],
            }
        ],
        [
            {
                "type": "paragraph",
                "content": [{"type": "text", "value": "x", "onclick": "steal()"}],
            }
        ],
        [
            {
                "type": "paragraph",
                "content": [{"type": "text", "value": "x", "href": "javascript:1"}],
            }
        ],
    ):
        refused = _create(series_study, {"kind": "markdown:v1", "title": "Bad", "blocks": blocks})
        assert refused.status_code == 422, refused.text

    missing = _create(series_study, _markdown_spec(uuid4()))
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "not_found"


def test_markdown_freezes_the_exact_evidence_it_cited(series_study):
    chart_id = _created_artifact(series_study, _timeseries_spec(series_study))
    cited = _detail(series_study, chart_id)["head_materialization"]
    narrative_id = _created_artifact(series_study, _markdown_spec(cited["id"]))
    payload = _detail(series_study, narrative_id)["head_materialization"]["payload"]
    assert payload["citations"] == [
        {
            "materialization_id": cited["id"],
            "artifact_id": str(chart_id),
            "version_id": cited["version_id"],
            "label": "Fig 1",
            "payload_hash": cited["payload_hash"],
        }
    ]

    versioned = series_study.client.post(
        f"/api/artifacts/{chart_id}/versions",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(chart_id)},
        json={"spec": _timeseries_spec(series_study, point_budget=4)},
    )
    assert versioned.status_code == 200, versioned.text
    unchanged = _detail(series_study, narrative_id)["head_materialization"]["payload"]
    assert unchanged["citations"][0]["materialization_id"] == cited["id"]
    assert unchanged["citations"][0]["payload_hash"] == cited["payload_hash"]


def test_reads_are_private_paged_and_scoped_to_their_own_cursor(series_study):
    from app.db import database as database_module

    for index in range(3):
        _created_artifact(
            series_study, {**_timeseries_spec(series_study), "title": f"Chart {index}"}
        )

    statements = []

    def count(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(database_module.engine, "before_cursor_execute", count)
    try:
        whole = series_study.client.get("/api/artifacts", params={"limit": 100})
    finally:
        event.remove(database_module.engine, "before_cursor_execute", count)
    assert len(whole.json()["items"]) == 3
    assert all(item["freshness"]["data_state"] == "fresh" for item in whole.json()["items"])
    # Freshness for a whole page is three grouped reads plus the bounded current-identity
    # lookups, not a per-row fan-out; a page of a hundred costs the same as this one.
    assert len(statements) <= 12, statements

    listed = series_study.client.get("/api/artifacts", params={"limit": 2})
    assert listed.status_code == 200, listed.text
    assert listed.headers["Cache-Control"] == "private, no-store"
    body = listed.json()
    assert len(body["items"]) == 2 and body["next_cursor"]
    second = series_study.client.get(
        "/api/artifacts", params={"limit": 2, "cursor": body["next_cursor"]}
    )
    assert second.status_code == 200
    assert {item["id"] for item in second.json()["items"]}.isdisjoint(
        {item["id"] for item in body["items"]}
    )
    foreign = series_study.client.get(
        "/api/artifacts",
        params={"limit": 2, "cursor": body["next_cursor"], "state": "active"},
    )
    assert foreign.status_code == 422
    assert foreign.json() == {"detail": {"code": "invalid_cursor"}}
    assert foreign.headers["Cache-Control"] == "private, no-store"
    assert series_study.client.get("/api/artifacts", params={"limit": 101}).status_code == 422


def test_artifact_search_matches_literal_titles_and_scopes_the_cursor(series_study):
    for title in ("Methanol %_ chart", "Methanol AB chart", "Methanol %_ overlay"):
        _created_artifact(series_study, {**_timeseries_spec(series_study), "title": title})

    params = {"search": "mEtHaNoL %_", "freshness": "fresh", "limit": 1}
    first = series_study.client.get("/api/artifacts", params=params)
    assert first.status_code == 200, first.text
    assert [item["title"] for item in first.json()["items"]] == ["Methanol %_ overlay"]
    cursor = first.json()["next_cursor"]
    assert cursor
    second = series_study.client.get("/api/artifacts", params={**params, "cursor": cursor})
    assert second.status_code == 200, second.text
    assert [item["title"] for item in second.json()["items"]] == ["Methanol %_ chart"]
    wrong_search = series_study.client.get(
        "/api/artifacts", params={**params, "search": "methanol", "cursor": cursor}
    )
    assert wrong_search.status_code == 422
    assert wrong_search.json()["detail"]["code"] == "invalid_cursor"


def test_commands_require_the_current_revision_and_a_key(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    missing = series_study.client.post(
        f"/api/artifacts/{artifact_id}/archive", headers={"Idempotency-Key": str(uuid4())}
    )
    assert missing.status_code == 428
    assert missing.json()["detail"]["code"] == "precondition_required"
    stale = series_study.client.post(
        f"/api/artifacts/{artifact_id}/archive",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": '"artifact:%s:99"' % artifact_id,
        },
    )
    assert stale.status_code == 412
    assert stale.json()["detail"]["code"] == "precondition_failed"
    keyless = series_study.client.post(
        "/api/artifacts", json={"spec": _timeseries_spec(series_study)}
    )
    assert keyless.status_code == 422
    assert keyless.json()["detail"]["code"] == "idempotency_key_required"


def test_hidden_and_foreign_identities_stay_a_generic_not_found(series_study):
    unknown = uuid4()
    for path in (
        f"/api/artifacts/{unknown}",
        f"/api/artifacts/{unknown}/versions",
        f"/api/artifact-materializations/{unknown}",
        f"/api/artifact-materialization-requests/{unknown}",
    ):
        answer = series_study.client.get(path)
        assert answer.status_code == 404, path
        assert answer.json()["detail"] == {"code": "not_found"}, path
        assert str(unknown) not in answer.text


def test_a_preview_writes_nothing_and_reports_the_same_hashes_a_save_would(series_study):
    before = _counts(series_study.engine)
    preview = series_study.client.post(
        "/api/artifacts/preview", json={"spec": _timeseries_spec(series_study)}
    )
    assert preview.status_code == 200, preview.text
    assert preview.headers["Cache-Control"] == "private, no-store"
    assert _counts(series_study.engine) == before

    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    saved = _detail(series_study, artifact_id)["head_materialization"]
    assert preview.json()["payload"] == saved["payload"]
    assert preview.json()["input_vector_hash"] == saved["input_vector_hash"]
    assert (
        preview.json()["definition_hash"]
        == _detail(series_study, artifact_id)["head_version"]["definition_hash"]
    )


def _counts(engine):
    with Session(engine) as db:
        return tuple(
            db.query(model).count()
            for model in (Artifact, ArtifactVersion, ArtifactMaterialization, ArtifactDependency)
        )


def test_strict_audit_failure_rolls_the_whole_command_back(series_study, monkeypatch):
    from app.services import artifacts as service

    def refuse(*args, **kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(service, "log_event", refuse)
    with pytest.raises(RuntimeError):
        _create(series_study, _timeseries_spec(series_study))
    monkeypatch.undo()
    assert _counts(series_study.engine) == (0, 0, 0, 0)


def test_a_direct_payload_edit_is_refused_after_publication(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    materialization_id = _detail(series_study, artifact_id)["head_materialization"]["id"]
    with Session(series_study.engine) as db:
        with pytest.raises(IntegrityError, match="materializations are immutable"):
            db.execute(
                text("UPDATE artifact_materializations SET payload_hash = :digest WHERE id = :id"),
                {"digest": "c" * 64, "id": materialization_id},
            )
        db.rollback()
        stored = db.scalar(
            select(ArtifactMaterialization.payload_hash).where(
                ArtifactMaterialization.id == materialization_id
            )
        )
    assert stored != "c" * 64


def test_commands_are_unavailable_while_the_capability_is_disabled(series_study, monkeypatch):
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "false")
    refused = _create(series_study, _timeseries_spec(series_study))
    assert refused.status_code == 404
    assert refused.json()["detail"]["capability"] == "artifacts"
    assert series_study.client.get("/api/artifacts").status_code == 200
    assert (
        series_study.client.post(
            "/api/artifacts/preview", json={"spec": _timeseries_spec(series_study)}
        ).status_code
        == 200
    )


def test_the_storage_measurement_reports_the_artifact_payload_bytes_it_holds(
    artifact_study, tmp_path
):
    from time import monotonic

    from app.services.retained_storage_operations import measure

    with Session(artifact_study.engine) as db:
        before = measure(
            db,
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            storage_root=tmp_path,
            deadline=monotonic() + 10,
        )
    assert before.budget is not None
    assert before.workspace_ledger.artifact_payload_count == 0
    assert before.workspace_ledger.artifact_payload_bytes == 0

    artifact_id = _created_artifact(artifact_study, _timeseries_spec(artifact_study))
    saved = _detail(artifact_study, artifact_id)["head_materialization"]
    with Session(artifact_study.engine) as db:
        after = measure(
            db,
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            storage_root=tmp_path,
            deadline=monotonic() + 10,
        )
    assert after.workspace_ledger.artifact_payload_count == 1
    assert after.workspace_ledger.artifact_payload_bytes == saved["payload_bytes"]
    assert after.volume_ledger.artifact_payload_bytes == saved["payload_bytes"]
    # Nothing charges this growth yet: the allowance the operator reviewed is unmoved.
    assert after.budget == before.budget


def test_evidence_past_the_payload_ceiling_is_refused_before_it_is_stored(series_study):
    before = _counts(series_study.engine)
    with pytest.MonkeyPatch.context() as ceiling:
        ceiling.setattr("app.services.artifact_kinds.PAYLOAD_BYTES", 512)
        preview = series_study.client.post(
            "/api/artifacts/preview", json={"spec": _timeseries_spec(series_study)}
        )
        assert preview.status_code == 413, preview.text
        assert preview.json()["detail"]["code"] == "artifact_payload_too_large"

        created = _create(series_study, _timeseries_spec(series_study))
        assert created.status_code == 413, created.text
        assert created.json()["detail"]["code"] == "artifact_payload_too_large"
        assert _counts(series_study.engine) == before

    assert _create(series_study, _timeseries_spec(series_study)).status_code == 201


def test_a_run_whose_cell_was_missing_is_still_pinned_for_freshness(artifact_study):
    without_result = artifact_study.run_ids[1]
    with Session(artifact_study.engine) as db:
        db.execute(
            delete(ExperimentResponseResult).where(
                ExperimentResponseResult.run_id == without_result
            )
        )
        db.commit()

    table_id = _created_artifact(artifact_study, _table_spec(artifact_study))
    detail = _detail(artifact_study, table_id)
    edges = detail["head_materialization"]["input_manifest"]["dependencies"]
    assert {UUID(edge["run_id"]) for edge in edges if edge["edge_kind"] == "run"} == set(
        artifact_study.run_ids
    )
    assert {UUID(edge["run_id"]) for edge in edges if edge["edge_kind"] == "response_result"} == {
        artifact_study.run_ids[0]
    }
    assert detail["artifact"]["freshness"]["data_state"] == "fresh"

    with Session(artifact_study.engine) as db:
        bump_run_data_revisions(db, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[without_result])
        db.commit()
    freshness = _detail(artifact_study, table_id)["artifact"]["freshness"]
    assert freshness["data_state"] == "stale"
    assert freshness["reasons"] == ["run_changed"]


def test_a_role_scoped_kpi_reports_the_denominators_of_the_scope_it_pins(artifact_study):
    kpi_id = _created_artifact(artifact_study, _kpi_spec(artifact_study, sample_role="treatment"))
    detail = _detail(artifact_study, kpi_id)
    payload = detail["head_materialization"]["payload"]
    assert payload["sample_role"] == "treatment"
    assert len(payload["contributors"]) == 1
    assert payload["eligible_count"] == 1
    assert payload["candidate_count"] == 1
    assert payload["exclusions"] == {}
    assert payload["value"] == pytest.approx(payload["contributors"][0]["value"])

    whole = _detail(artifact_study, _created_artifact(artifact_study, _kpi_spec(artifact_study)))[
        "head_materialization"
    ]
    assert whole["payload"]["candidate_count"] == 2
    assert whole["payload"]["eligible_count"] == 2
    assert whole["payload"]["value"] != payload["value"]


def test_a_kpi_naming_a_block_this_study_never_declared_is_refused(artifact_study):
    refused = _create(artifact_study, _kpi_spec(artifact_study, block_label="Block B"))
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "artifact_kpi_block_not_present"


_INSERT_RESPONSE_EDGE = text(
    "INSERT INTO artifact_dependencies"
    " (manifest_id, ordinal, workspace_id, edge_kind, experiment_id, response_id,"
    "  spec_version_id, analysis_run_id, analysis_result_id,"
    "  scientific_input_manifest_id, run_id, data_revision, catalogue_epoch)"
    " VALUES (:manifest_id, 900, :workspace_id, 'response_result', :experiment_id,"
    " :response_id, :spec_version_id, :analysis_run_id, :analysis_result_id,"
    " :scientific_input_manifest_id, :run_id, :data_revision, :catalogue_epoch)"
)


def test_direct_sql_refuses_a_response_edge_naming_a_foreign_spec_version(artifact_study):
    kpi_id = _created_artifact(artifact_study, _kpi_spec(artifact_study))
    chart_id = _created_artifact(artifact_study, _timeseries_spec(artifact_study))
    manifest = _detail(artifact_study, kpi_id)["head_materialization"]["input_manifest"]
    edge = next(item for item in manifest["dependencies"] if item["edge_kind"] == "response_result")
    parameters = {
        "manifest_id": _detail(artifact_study, chart_id)["head_materialization"]["input_manifest"][
            "id"
        ],
        "workspace_id": str(DEVELOPMENT_SANDBOX_ID),
        "experiment_id": edge["experiment_id"],
        "response_id": edge["response_id"],
        "spec_version_id": edge["spec_version_id"],
        "analysis_run_id": edge["analysis_run_id"],
        "analysis_result_id": edge["analysis_result_id"],
        "scientific_input_manifest_id": edge["scientific_input_manifest_id"],
        "run_id": edge["run_id"],
        "data_revision": edge["data_revision"],
        "catalogue_epoch": edge["catalogue_epoch"],
    }

    # Positive control: the same edge with its own spec version is accepted, so the
    # refusal below can only be the spec version and not some other broken column.
    with Session(artifact_study.engine) as db:
        db.execute(_INSERT_RESPONSE_EDGE, parameters)
        db.rollback()

    with Session(artifact_study.engine) as db:
        with pytest.raises(IntegrityError) as refusal:
            db.execute(_INSERT_RESPONSE_EDGE, {**parameters, "spec_version_id": str(uuid4())})
    assert refusal.value.orig.sqlstate == "23503"
    assert refusal.value.orig.diag.constraint_name == "artifact_dependencies_spec_version_fkey"


def _blocked(engine, statement, parameters):
    """Return the SQLSTATE a competing writer is refused with while the fence is held."""
    with Session(engine) as db:
        db.execute(text("SET lock_timeout = '500ms'"))
        with pytest.raises(OperationalError) as timed_out:
            db.execute(text(statement), parameters)
        db.rollback()
    return timed_out.value.orig.sqlstate


def test_the_input_fence_holds_the_response_spec_and_the_catalogue_epoch(
    artifact_study, monkeypatch
):
    from app.services import artifacts as service

    artifact_id = _created_artifact(artifact_study, _kpi_spec(artifact_study))
    fenced, release = Event(), Event()
    original = service.insert_materialization

    def hold_the_fence(*args, **kwargs):
        materialization = original(*args, **kwargs)
        fenced.set()
        release.wait(30)
        return materialization

    monkeypatch.setattr(service, "insert_materialization", hold_the_fence)
    published: list = []
    command = Thread(
        target=lambda: published.append(
            artifact_study.client.post(
                f"/api/artifacts/{artifact_id}/refresh",
                headers={
                    "Idempotency-Key": str(uuid4()),
                    "If-Match": artifact_study.etag(artifact_id),
                },
                json={"preparation": "inline"},
            )
        )
    )
    command.start()
    try:
        assert fenced.wait(30), "the command never reached its fence"
        assert (
            _blocked(
                artifact_study.engine,
                "UPDATE experiment_response_definitions"
                " SET retired_at = now(), is_primary = false WHERE id = :id",
                {"id": artifact_study.response_id},
            )
            == "55P03"
        )
        assert (
            _blocked(
                artifact_study.engine,
                "UPDATE experiment_response_spec_versions SET change_id = :change"
                " WHERE response_id = :id",
                {"change": uuid4(), "id": artifact_study.response_id},
            )
            == "55P03"
        )
        assert (
            _blocked(
                artifact_study.engine,
                "UPDATE scientific_catalog_epoch SET revision = revision + 1 WHERE id = 1",
                {},
            )
            == "55P03"
        )
    finally:
        release.set()
        command.join(60)
    assert published[0].status_code == 200, published[0].text


def test_preparation_holds_no_request_transaction_and_frees_its_slot_early(
    series_study, monkeypatch
):
    from app.services import artifacts as service

    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    prepare, refresh = service.prepare, service.refresh_artifact
    observed = {}

    def watch_preparation(*args, **kwargs):
        with Session(series_study.engine) as db:
            db.execute(text("SELECT pg_stat_clear_snapshot()"))
            observed["open_request_transactions"] = db.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                    " AND state = 'idle in transaction' AND pid <> pg_backend_pid()"
                )
            ).scalar_one()
        return prepare(*args, **kwargs)

    def watch_command(*args, **kwargs):
        with Session(series_study.engine) as db:
            observed["held_slots"] = (
                db.query(ScientificPreparationAdmission)
                .filter(ScientificPreparationAdmission.finished_at.is_(None))
                .count()
            )
        return refresh(*args, **kwargs)

    monkeypatch.setattr(service, "prepare", watch_preparation)
    monkeypatch.setattr(service, "refresh_artifact", watch_command)
    refreshed = series_study.client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(artifact_id)},
        json={"preparation": "inline"},
    )
    assert refreshed.status_code == 200, refreshed.text
    assert observed == {"open_request_transactions": 0, "held_slots": 0}


def test_a_dependency_edge_cannot_reach_outside_its_manifest_workspace(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    detail = _detail(series_study, artifact_id)
    manifest_id = detail["head_materialization"]["input_manifest"]["id"]
    foreign_run = uuid4()
    with Session(series_study.engine) as db:
        db.execute(
            text(
                "INSERT INTO runs (id, workspace_id, name)"
                " VALUES (:id, :workspace_id, 'Run of another workspace')"
            ),
            {"id": foreign_run, "workspace_id": str(COMPANY_HISTORY_ID)},
        )
        db.commit()

    statement = (
        "INSERT INTO artifact_dependencies"
        " (manifest_id, ordinal, workspace_id, edge_kind, run_id, data_revision)"
        " VALUES (:manifest_id, 800, :workspace_id, 'run', :run_id, 0)"
    )
    for workspace_id, constraint in (
        (DEVELOPMENT_SANDBOX_ID, "artifact_dependencies_run_fkey"),
        (COMPANY_HISTORY_ID, "artifact_dependencies_manifest_fkey"),
    ):
        with Session(series_study.engine) as db:
            with pytest.raises(IntegrityError) as refusal:
                db.execute(
                    text(statement),
                    {
                        "manifest_id": manifest_id,
                        "workspace_id": str(workspace_id),
                        "run_id": foreign_run,
                    },
                )
        assert refusal.value.orig.sqlstate == "23503"
        assert refusal.value.orig.diag.constraint_name == constraint


def test_another_workspace_reads_no_evidence_and_no_freshness_reason(series_study, api_client):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    detail = _detail(series_study, artifact_id)
    materialization_id = detail["head_materialization"]["id"]
    payload_hash = detail["head_materialization"]["payload_hash"]

    api_client(
        client=series_study.client,
        principal=Principal(
            id=WORKSPACE_ADMIN_USER_ID,
            display_name="Workspace admin",
            principal_type="user",
            roles=["admin"],
            active_workspace=WorkspaceAccess(
                id=COMPANY_HISTORY_ID, slug="company-history", name="History", role="admin"
            ),
        ),
    )
    elsewhere = {"X-Workspace-ID": str(COMPANY_HISTORY_ID)}
    try:
        for path in (
            f"/api/artifacts/{artifact_id}",
            f"/api/artifact-materializations/{materialization_id}",
        ):
            answer = series_study.client.get(path, headers=elsewhere)
            assert answer.status_code == 404, (path, answer.text)
            assert answer.json()["detail"] == {"code": "not_found"}, path
            assert payload_hash not in answer.text
        listed = series_study.client.get("/api/artifacts", headers=elsewhere)
        assert listed.status_code == 200, listed.text
        assert listed.json()["items"] == []
    finally:
        api_client(principal=series_study.actor, client=series_study.client)


def test_archiving_a_cited_artifact_makes_the_narrative_evidence_unavailable(series_study):
    chart_id = _created_artifact(series_study, _timeseries_spec(series_study))
    cited = _detail(series_study, chart_id)["head_materialization"]["id"]
    narrative_id = _created_artifact(series_study, _markdown_spec(cited))
    before = _detail(series_study, narrative_id)
    assert before["artifact"]["freshness"]["data_state"] == "fresh"

    archived = series_study.client.post(
        f"/api/artifacts/{chart_id}/archive",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(chart_id)},
    )
    assert archived.status_code == 200, archived.text

    after = _detail(series_study, narrative_id)
    assert after["artifact"]["freshness"]["data_state"] == "unavailable"
    assert after["artifact"]["freshness"]["reasons"] == ["citation_removed"]
    assert after["head_materialization"]["payload"] == before["head_materialization"]["payload"]
    assert (
        after["head_materialization"]["payload_hash"]
        == before["head_materialization"]["payload_hash"]
    )


def test_two_commands_sharing_one_precondition_leave_the_loser_a_412(series_study, monkeypatch):
    from app.services import artifacts as service

    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    etag = series_study.etag(artifact_id)
    original = service.insert_materialization
    reached, release = Event(), Event()

    def hold_the_first(*args, **kwargs):
        materialization = original(*args, **kwargs)
        if not reached.is_set():
            reached.set()
            release.wait(20)
        return materialization

    monkeypatch.setattr(service, "insert_materialization", hold_the_first)

    def refresh():
        return series_study.client.post(
            f"/api/artifacts/{artifact_id}/refresh",
            headers={"Idempotency-Key": str(uuid4()), "If-Match": etag},
            json={"preparation": "inline"},
        )

    answers: list = []

    def attempt() -> None:
        try:
            answers.append(refresh())
        except Exception as exc:  # noqa: BLE001 - the unfenced loser raised here
            answers.append(exc)

    winner = Thread(target=attempt)
    winner.start()
    try:
        assert reached.wait(20), "the first command never entered its transaction"
        loser = Thread(target=attempt)
        loser.start()
        sleep(0.5)
    finally:
        release.set()
        winner.join(30)
        loser.join(30)

    assert all(not isinstance(answer, Exception) for answer in answers), answers
    assert sorted(answer.status_code for answer in answers) == [200, 412]
    refused = next(answer for answer in answers if answer.status_code == 412)
    assert refused.json()["detail"]["code"] == "precondition_failed"
    assert refused.json()["detail"]["etag"] == series_study.etag(artifact_id)
    with Session(series_study.engine) as db:
        assert db.get(Artifact, artifact_id).record_revision == 2


def test_the_listing_filters_by_kind_and_by_freshness_behind_its_own_cursor(artifact_study):
    chart_id = _created_artifact(artifact_study, _timeseries_spec(artifact_study))
    table_id = _created_artifact(artifact_study, _table_spec(artifact_study))
    _created_artifact(artifact_study, _kpi_spec(artifact_study))

    def listed(**query):
        answer = artifact_study.client.get("/api/artifacts", params=query)
        assert answer.status_code == 200, answer.text
        return answer.json()

    charts = listed(kind="timeseries:v1")
    assert [UUID(item["id"]) for item in charts["items"]] == [chart_id]
    assert charts["next_cursor"] is None
    assert {item["kind"] for item in listed()["items"]} == {
        "timeseries:v1",
        "response_table:v1",
        "kpi:v1",
    }

    assert len(listed(freshness="fresh")["items"]) == 3
    assert listed(freshness="stale")["items"] == []

    with Session(artifact_study.engine) as db:
        bump_run_data_revisions(
            db, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[artifact_study.run_ids[0]]
        )
        db.commit()
    stale = listed(freshness="stale")
    assert len(stale["items"]) == 3
    assert {chart_id, table_id} <= {UUID(item["id"]) for item in stale["items"]}
    assert all(item["freshness"]["data_state"] == "stale" for item in stale["items"])
    assert listed(freshness="fresh")["items"] == []
    assert [UUID(item["id"]) for item in listed(kind="response_table:v1")["items"]] == [table_id]

    paged = listed(freshness="stale", limit=1)
    assert len(paged["items"]) == 1 and paged["next_cursor"]
    following = listed(freshness="stale", limit=1, cursor=paged["next_cursor"])
    assert len(following["items"]) == 1
    assert following["items"][0]["id"] != paged["items"][0]["id"]

    crossed = artifact_study.client.get(
        "/api/artifacts", params={"freshness": "fresh", "cursor": paged["next_cursor"]}
    )
    assert crossed.status_code == 422
    assert crossed.json()["detail"]["code"] == "invalid_cursor"


def test_a_saved_chart_keeps_the_run_label_it_was_captured_under(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    captured = _detail(series_study, artifact_id)["head_materialization"]
    payload = captured["payload"]
    labels = {UUID(item["run_id"]): item["run_label"] for item in payload["series"]}
    assert labels == {
        run_id: f"Artifact run {index}" for index, run_id in enumerate(series_study.run_ids)
    }

    with Session(series_study.engine) as db:
        db.execute(
            text("UPDATE runs SET name = 'Renamed run' WHERE id = :id"),
            {"id": series_study.run_ids[0]},
        )
        db.commit()
    after = _detail(series_study, artifact_id)["head_materialization"]["payload"]
    assert {item["run_label"] for item in after["series"]} == set(labels.values())
    refreshed = series_study.client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(artifact_id)},
        json={"preparation": "inline"},
    )
    assert refreshed.status_code == 200, refreshed.text
    rebuilt = _detail(series_study, artifact_id)["head_materialization"]["payload"]
    assert {item["run_label"] for item in rebuilt["series"]} == {"Renamed run", "Artifact run 1"}
    kept = series_study.client.get(f"/api/artifact-materializations/{captured['id']}")
    assert kept.status_code == 200, kept.text
    assert kept.json()["payload"] == after

    versioned = series_study.client.post(
        f"/api/artifacts/{artifact_id}/versions",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(artifact_id)},
        json={"spec": _timeseries_spec(series_study, point_budget=4)},
    )
    assert versioned.status_code == 200, versioned.text
    republished = _detail(series_study, artifact_id)["head_materialization"]["payload"]
    assert {item["run_label"] for item in republished["series"]} == {
        "Renamed run",
        "Artifact run 1",
    }


def test_a_saved_kpi_names_each_contributor_by_the_run_label_it_was_captured_under(
    artifact_study,
):
    kpi_id = _created_artifact(artifact_study, _kpi_spec(artifact_study))
    captured = _detail(artifact_study, kpi_id)["head_materialization"]
    labels = {
        UUID(item["run_id"]): item["run_label"] for item in captured["payload"]["contributors"]
    }
    assert labels == {
        run_id: f"Artifact run {index}" for index, run_id in enumerate(artifact_study.run_ids)
    }

    with Session(artifact_study.engine) as db:
        db.execute(
            text("UPDATE runs SET name = 'Renamed run' WHERE id = :id"),
            {"id": artifact_study.run_ids[0]},
        )
        db.commit()
    refreshed = artifact_study.client.post(
        f"/api/artifacts/{kpi_id}/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": artifact_study.etag(kpi_id)},
        json={"preparation": "inline"},
    )
    assert refreshed.status_code == 200, refreshed.text
    rebuilt = _detail(artifact_study, kpi_id)["head_materialization"]["payload"]
    assert {item["run_label"] for item in rebuilt["contributors"]} == {
        "Renamed run",
        "Artifact run 1",
    }
    kept = artifact_study.client.get(f"/api/artifact-materializations/{captured['id']}")
    assert kept.status_code == 200, kept.text
    assert kept.json()["payload"] == captured["payload"]


def test_a_saved_chart_pins_runs_acquisitions_and_verified_sources(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    detail = _detail(series_study, artifact_id)
    payload = detail["head_materialization"]["payload"]
    edges = detail["head_materialization"]["input_manifest"]["dependencies"]
    assert {edge["edge_kind"] for edge in edges} == {
        "run",
        "acquisition",
        "data_source",
        "experiment",
    }
    assert {UUID(edge["run_id"]) for edge in edges if edge["edge_kind"] == "run"} == set(
        series_study.run_ids
    )

    with Session(series_study.engine) as db:
        uploaded = dict(
            db.execute(
                text(
                    "SELECT d.id, d.run_id FROM data_sources d"
                    " JOIN uploaded_files u ON u.id = d.uploaded_file_id"
                )
            ).all()
        )
    expected = {
        str(source_id): hashlib.sha256(
            f"synthetic fixture source for {run_id}\n".encode()
        ).hexdigest()
        for source_id, run_id in uploaded.items()
    }
    assert expected

    assert {
        edge["data_source_id"]: edge["source_sha256"]
        for edge in edges
        if edge["edge_kind"] == "data_source"
    } == expected
    assert {source["data_source_id"]: source["sha256"] for source in payload["sources"]} == expected


def test_direct_sql_refuses_a_source_edge_without_its_digest(artifact_study):
    artifact_id = _created_artifact(artifact_study, _timeseries_spec(artifact_study))
    detail = _detail(artifact_study, artifact_id)
    edge = next(
        item
        for item in detail["head_materialization"]["input_manifest"]["dependencies"]
        if item["edge_kind"] == "data_source"
    )
    # A prepared-study manifest pins no source of its own, so the same edge inserted
    # there collides with nothing and the refusal below can only be the missing digest.
    manifest_id = _detail(
        artifact_study, _created_artifact(artifact_study, _table_spec(artifact_study))
    )["head_materialization"]["input_manifest"]["id"]
    statement = text(
        "INSERT INTO artifact_dependencies"
        " (manifest_id, ordinal, workspace_id, edge_kind, data_source_id, source_sha256)"
        " VALUES (:manifest_id, 700, :workspace_id, 'data_source', :data_source_id, :digest)"
    )
    parameters = {
        "manifest_id": manifest_id,
        "workspace_id": str(DEVELOPMENT_SANDBOX_ID),
        "data_source_id": edge["data_source_id"],
        "digest": edge["source_sha256"],
    }

    # Positive control: the same edge carrying its digest is accepted.
    with Session(artifact_study.engine) as db:
        db.execute(statement, parameters)
        db.rollback()

    with Session(artifact_study.engine) as db:
        with pytest.raises(IntegrityError) as refusal:
            db.execute(statement, {**parameters, "digest": None})
    assert refusal.value.orig.sqlstate == "23514"
    assert refusal.value.orig.diag.constraint_name == "chk_artifact_dep_shape"


def test_a_delegated_agent_publishes_an_attributed_definition(series_study, api_client):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    expiry = datetime(2030, 1, 1, tzinfo=timezone.utc)
    credential_id = uuid4()
    with Session(series_study.engine) as db:
        db.add(
            DelegatedCredential(
                id=credential_id,
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                user_id=DEVELOPER_USER_ID,
                name="bench agent",
                secret_hash="d" * 64,
                fingerprint=short_fingerprint(b"d" * 64),
                role_ceiling="scientist",
                resource_mode="workspace",
                expires_at=expiry,
            )
        )
        db.commit()
    delegated = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Developer via agent",
        principal_type="user",
        roles=["scientist"],
        credential_type="delegated",
        credential_expires_at=expiry,
        delegated=DelegatedGrant(
            credential_id=credential_id,
            fingerprint=short_fingerprint(b"d" * 64),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            role_ceiling="scientist",
            resource_mode="workspace",
            scopes=frozenset({"artifacts:draft"}),
            run_ids=frozenset(),
            expires_at=expiry,
        ),
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID,
            slug="development-sandbox",
            name="Sandbox",
            role="scientist",
        ),
    )
    api_client(principal=delegated, client=series_study.client)
    try:
        versioned = series_study.client.post(
            f"/api/artifacts/{artifact_id}/versions",
            headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(artifact_id)},
            json={"spec": _timeseries_spec(series_study, point_budget=4)},
        )
        assert versioned.status_code == 200, versioned.text
    finally:
        api_client(principal=series_study.actor, client=series_study.client)

    with Session(series_study.engine) as db:
        version = db.get(
            ArtifactVersion, UUID(_detail(series_study, artifact_id)["artifact"]["head_version_id"])
        )
        assert version.credential_kind == "delegated"
        assert version.principal_type == "user"
        assert version.actor_name == "Developer via agent"
        assert version.session_id is None and version.api_key_fingerprint is None
        assert version.credential_expires_at is not None


def test_a_narrative_may_cite_evidence_whose_artifact_is_already_archived(series_study):
    """Archiving removes no byte of an immutable payload, so the citation still resolves."""
    chart_id = _created_artifact(series_study, _timeseries_spec(series_study))
    cited = _detail(series_study, chart_id)["head_materialization"]["id"]
    archived = series_study.client.post(
        f"/api/artifacts/{chart_id}/archive",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(chart_id)},
    )
    assert archived.status_code == 200, archived.text

    narrative_id = _created_artifact(series_study, _markdown_spec(cited))
    detail = _detail(series_study, narrative_id)
    assert detail["artifact"]["freshness"]["data_state"] == "unavailable"
    assert detail["artifact"]["freshness"]["reasons"] == ["citation_removed"]
    assert detail["head_materialization"]["payload"]["citations"][0]["materialization_id"] == cited


def test_a_kind_that_prepares_inline_only_refuses_a_durable_request(series_study):
    chart_id = _created_artifact(series_study, _timeseries_spec(series_study))
    cited = _detail(series_study, chart_id)["head_materialization"]["id"]
    catalogue = series_study.client.get("/api/artifact-kinds").json()["kinds"]
    assert {entry["kind"]: entry["supports_async_preparation"] for entry in catalogue}[
        "markdown:v1"
    ] is False

    refused = series_study.client.post(
        "/api/artifacts",
        headers={"Idempotency-Key": str(uuid4())},
        json={"spec": _markdown_spec(cited), "preparation": "async"},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "artifact_async_preparation_unsupported"
    assert refused.headers["Cache-Control"] == "private, no-store"

    narrative_id = _created_artifact(series_study, _markdown_spec(cited))
    version = series_study.client.post(
        f"/api/artifacts/{narrative_id}/versions",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(narrative_id)},
        json={"spec": _markdown_spec(cited), "preparation": "async"},
    )
    assert version.status_code == 409, version.text
    assert version.json()["detail"]["code"] == "artifact_async_preparation_unsupported"
    refresh = series_study.client.post(
        f"/api/artifacts/{narrative_id}/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(narrative_id)},
        json={"preparation": "async"},
    )
    assert refresh.status_code == 409, refresh.text
    assert refresh.json()["detail"]["code"] == "artifact_async_preparation_unsupported"


_INSERT_BARE_ARTIFACT = text(
    """
    INSERT INTO artifacts (
        id, workspace_id, kind, title, version_count, created_at,
        principal_id, principal_type, actor_name, credential_kind
    ) VALUES (
        :id, :workspace_id, 'markdown:v1', :title, 0, :created_at,
        :principal_id, 'user', 'Synthetic author', 'development'
    )
    """
)


def test_a_listing_cursor_keeps_the_rows_that_share_its_timestamp(series_study):
    """Rows tied on ``created_at`` are separated by their identity, not dropped."""
    moment = datetime(2099, 1, 1, tzinfo=timezone.utc)
    identities = sorted(uuid4() for _ in range(3))
    with Session(series_study.engine) as db:
        for index, identity in enumerate(identities):
            db.execute(
                _INSERT_BARE_ARTIFACT,
                {
                    "id": identity,
                    "workspace_id": DEVELOPMENT_SANDBOX_ID,
                    "title": f"Tied artifact {index}",
                    "created_at": moment,
                    "principal_id": DEVELOPER_USER_ID,
                },
            )
        db.commit()

    seen, cursor = [], None
    for _ in range(3):
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = series_study.client.get("/api/artifacts", params=params)
        assert page.status_code == 200, page.text
        body = page.json()
        seen.extend(item["id"] for item in body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert [str(identity) for identity in reversed(identities)] == [
        item for item in seen if UUID(item) in set(identities)
    ]


def test_a_stored_payload_still_hashes_to_the_digest_it_was_published_under(migrated_engine):
    """PostgreSQL stores jsonb numbers as numeric; the canonical profile spells them its way."""
    values = [1e20, 1e16, 1.7976931348623157e308, 1e-20, 0.1, 2.0, -0.0, 5e-324]
    document = canonical_object({"kind": "kpi:v1", "values": values}, ARTIFACT_V1)
    with Session(migrated_engine) as db:
        stored = db.execute(
            select(cast(text(":document"), JSONB)).params(
                document=canonical_bytes(document, ARTIFACT_V1).decode()
            )
        ).scalar_one()
    assert payload_digest(stored) == payload_digest(document)
    assert canonical_bytes(stored, ARTIFACT_V1) == canonical_bytes(document, ARTIFACT_V1)
