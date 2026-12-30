"""Artifact kinds, immutability across versioning, dedup, races and freshness."""

import hashlib
from datetime import datetime, timezone
from threading import Event, Thread
from time import sleep
from unittest.mock import Mock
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
    complete_materialization,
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
    "assay_results",
)


def _command(study, artifact_id, action, body=None):
    return study.client.post(
        f"/api/artifacts/{artifact_id}/{action}",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": study.etag(artifact_id)},
        json=body,
    )


def _change_source(study, run_id):
    with Session(study.engine) as db, db.begin():
        bump_run_data_revisions(db, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[run_id])


def _rename_first_run(study):
    with Session(study.engine) as db, db.begin():
        db.get_one(Run, study.run_ids[0]).name = "Renamed run"


def test_the_listing_scopes_and_filters_artifacts_behind_its_own_cursor(artifact_study):
    study = artifact_study
    runs = len(study.run_ids)
    chart_id = _created_artifact(study, _timeseries_spec(study))
    all_metrics_id = _created_artifact(study, _timeseries_spec(study, metric_ids=None))
    table_id = _created_artifact(study, _table_spec(study))
    kpi_id = _created_artifact(study, _kpi_spec(study))

    def listed(**query):
        answer = study.client.get("/api/artifacts", params=query)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def ids(page):
        return {UUID(item["id"]) for item in page["items"]}

    every = {chart_id, all_metrics_id, table_id, kpi_id}
    assert ids(listed(kind="timeseries:v1")) == {chart_id, all_metrics_id}
    assert ids(listed(kind="response_table:v1")) == {table_id}
    assert ids(listed()) == ids(listed(freshness="fresh")) == every
    assert listed(freshness="stale")["items"] == []

    _change_source(study, study.run_ids[0])
    stale = listed(freshness="stale")
    assert ids(stale) == every
    assert all(item["freshness"]["data_state"] == "stale" for item in stale["items"])
    assert listed(freshness="fresh")["items"] == []

    paged = listed(freshness="stale", limit=1)
    following = listed(freshness="stale", limit=1, cursor=paged["next_cursor"])
    assert len(paged["items"]) == len(following["items"]) == 1
    assert ids(following) != ids(paged)
    crossed = study.client.get(
        "/api/artifacts", params={"freshness": "fresh", "cursor": paged["next_cursor"]}
    )
    assert crossed.status_code == 422
    assert crossed.json()["detail"]["code"] == "invalid_cursor"

    cited = _detail(study, chart_id)["head_materialization"]["id"]
    narrative_id = _created_artifact(study, _markdown_spec(cited))
    scopes = {UUID(item["id"]): item["scope"] for item in listed(limit=100)["items"]}
    empty = {
        "run_count": None,
        "metric_count": None,
        "response_count": None,
        "citation_count": None,
    }
    assert scopes == {
        chart_id: empty | {"run_count": runs, "metric_count": 1},
        all_metrics_id: empty | {"run_count": runs},
        table_id: empty | {"run_count": runs},
        kpi_id: empty | {"run_count": runs, "response_count": 1},
        narrative_id: empty | {"citation_count": 1},
    }
    assert _detail(study, kpi_id)["artifact"]["scope"] == scopes[kpi_id]


def test_tables_and_kpis_read_and_pin_published_scalars_only(artifact_study, inline_author):
    from app.db import database as database_module

    study = artifact_study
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
        _created_artifact(study, _timeseries_spec(study))
        assert "measurement_channels" in touched
        touched.clear()
        table_id = _created_artifact(study, _table_spec(study))
        kpi_id = _created_artifact(study, _kpi_spec(study))
    finally:
        event.remove(database_module.engine, "before_cursor_execute", record)
    assert touched == [], touched
    table = _detail(study, table_id)["head_materialization"]
    assert table["payload"]["kind"] == "response_table:v1"

    head = _detail(study, kpi_id)["head_materialization"]
    whole = head["payload"]
    values = [item["value"] for item in whole["contributors"]]
    assert whole["statistic"] == "mean"
    assert len(values) == whole["eligible_count"] == whole["candidate_count"] == 2
    assert whole["value"] == pytest.approx(sum(values) / len(values))
    edges = head["input_manifest"]["dependencies"]
    pinned = [edge for edge in edges if edge["edge_kind"] == "response_result"]
    assert {edge["analysis_result_id"] for edge in pinned} == {
        item["analysis_result_id"] for item in whole["contributors"]
    }
    assert all(edge["scientific_input_manifest_id"] and edge["spec_version_id"] for edge in pinned)
    assert any(edge["edge_kind"] == "experiment" for edge in edges)


def test_a_role_scoped_kpi_reports_the_denominators_of_the_scope_it_pins(
    artifact_study, inline_author
):
    study = artifact_study
    whole_id = _created_artifact(study, _kpi_spec(study))
    whole = _detail(study, whole_id)["head_materialization"]["payload"]
    assert whole["eligible_count"] == whole["candidate_count"] == 2

    treated_id = _created_artifact(study, _kpi_spec(study, sample_role="treatment"))
    treated = _detail(study, treated_id)["head_materialization"]["payload"]
    [contributor] = treated["contributors"]
    assert treated["sample_role"] == "treatment"
    assert treated["eligible_count"] == treated["candidate_count"] == 1
    assert treated["exclusions"] == {}
    assert treated["value"] == pytest.approx(contributor["value"])
    assert treated["value"] != whole["value"]

    refused = _create(study, _kpi_spec(study, block_label="Block B"))
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "artifact_kpi_block_not_present"


def test_a_saved_chart_matches_its_preview_and_pins_its_sources(series_study):
    study = series_study
    before = _counts(study.engine)
    preview = study.client.post("/api/artifacts/preview", json={"spec": _timeseries_spec(study)})
    assert preview.status_code == 200, preview.text
    assert preview.headers["Cache-Control"] == "private, no-store"
    assert _counts(study.engine) == before

    artifact_id = _created_artifact(study, _timeseries_spec(study))
    detail = _detail(study, artifact_id)
    saved = detail["head_materialization"]
    assert preview.json()["payload"] == saved["payload"]
    assert preview.json()["input_vector_hash"] == saved["input_vector_hash"]
    assert preview.json()["definition_hash"] == detail["head_version"]["definition_hash"]

    edges = saved["input_manifest"]["dependencies"]
    assert {edge["edge_kind"] for edge in edges} >= {"run", "acquisition", "data_source"}
    assert {UUID(edge["run_id"]) for edge in edges if edge["edge_kind"] == "run"} == set(
        study.run_ids
    )
    with Session(study.engine) as db:
        uploaded = db.execute(
            text(
                "SELECT d.id, d.run_id FROM data_sources d"
                " JOIN uploaded_files u ON u.id = d.uploaded_file_id"
            )
        ).all()
    expected = {
        str(source_id): hashlib.sha256(
            f"synthetic fixture source for {run_id}\n".encode()
        ).hexdigest()
        for source_id, run_id in uploaded
    }
    assert expected
    assert {
        edge["data_source_id"]: edge["source_sha256"]
        for edge in edges
        if edge["edge_kind"] == "data_source"
    } == expected
    assert {
        source["data_source_id"]: source["sha256"] for source in saved["payload"]["sources"]
    } == expected

    with Session(study.engine) as db:
        with pytest.raises(IntegrityError, match="materializations are immutable"):
            db.execute(
                text("UPDATE artifact_materializations SET payload_hash = :digest WHERE id = :id"),
                {"digest": "c" * 64, "id": saved["id"]},
            )
    assert _detail(study, artifact_id)["head_materialization"] == saved


def test_a_chart_reports_changed_archived_and_unreadable_evidence(series_study, guarded_database):
    study = series_study
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    before = _detail(study, artifact_id)["head_materialization"]
    _change_source(study, study.run_ids[0])
    complete_materialization(study, _command(study, artifact_id, "refresh"))
    after = _detail(study, artifact_id)["head_materialization"]
    assert after["id"] != before["id"]
    assert after["input_vector_hash"] != before["input_vector_hash"]

    with Session(study.engine) as db, db.begin():
        db.get_one(Run, study.run_ids[0]).status = "archived"
    freshness = _detail(study, artifact_id)["artifact"]["freshness"]
    assert (freshness["data_state"], freshness["render_state"]) == ("unavailable", "supported")
    assert "run_archived" in freshness["reasons"]
    saved = study.client.get(f"/api/artifact-materializations/{after['id']}")
    assert saved.status_code == 200
    assert saved.json()["payload"] == after["payload"]

    owner = create_engine(guarded_database.migration_database_url)
    try:
        for change in (
            "renderer_build = 'artifact-payload-0'",
            f"renderer_build = '{after['renderer_build']}', payload = payload - 'series'",
        ):
            with owner.begin() as connection:
                connection.execute(
                    text("ALTER TABLE artifact_materializations DISABLE TRIGGER USER")
                )
                connection.execute(
                    text(f"UPDATE artifact_materializations SET {change} WHERE id = :id"),
                    {"id": after["id"]},
                )
                connection.execute(
                    text("ALTER TABLE artifact_materializations ENABLE TRIGGER USER")
                )
            freshness = _detail(study, artifact_id)["artifact"]["freshness"]
            assert freshness["render_state"] == "unsupported"
    finally:
        owner.dispose()


def test_a_delegated_author_publishes_attributed_evidence_or_nothing(
    series_study, inline_author, monkeypatch
):
    from app.services import artifacts as service

    study = series_study
    spec = _timeseries_spec(study)
    with monkeypatch.context() as ceiling:
        ceiling.setattr("app.services.artifact_preparation.PAYLOAD_BYTES", 512)
        preview = study.client.post("/api/artifacts/preview", json={"spec": spec})
        for refused in (preview, _create(study, spec)):
            assert refused.status_code == 413, refused.text
            assert refused.json()["detail"]["code"] == "artifact_payload_too_large"
    assert _counts(study.engine) == (0, 0, 0, 0)

    artifact_id = _created_artifact(study, spec)
    versioned = _command(
        study, artifact_id, "versions", {"spec": _timeseries_spec(study, point_budget=4)}
    )
    assert versioned.status_code == 200, versioned.text
    with Session(study.engine) as db:
        version = db.get_one(
            ArtifactVersion, UUID(_detail(study, artifact_id)["artifact"]["head_version_id"])
        )
        assert version.credential_kind == "delegated"
        assert version.principal_type == "user"
        assert version.actor_name == "Developer via agent"
        assert version.session_id is None
        assert version.credential_expires_at is not None

    published = _counts(study.engine)
    original = service.prepare

    def edit_after_preparing(actor, spec):
        prepared = original(actor, spec)
        _change_source(study, study.run_ids[0])
        return prepared

    with monkeypatch.context() as patched:
        patched.setattr(service, "prepare", edit_after_preparing)
        refused = _command(study, artifact_id, "refresh")
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "inputs_changed"
    assert refused.headers["Retry-After"] == "1"
    assert refused.headers["Cache-Control"] == "private, no-store"
    assert _counts(study.engine) == published
    freshness = _detail(study, artifact_id)["artifact"]["freshness"]
    assert (freshness["data_state"], freshness["reasons"]) == ("stale", ["run_changed"])


def test_artifact_requests_are_refused_with_their_reasons(series_study, monkeypatch):
    study = series_study
    for unread in (
        {"type": "html", "value": "<script>alert(1)</script>"},
        {
            "type": "paragraph",
            "content": [{"type": "image", "src": "https://example.test/a.png"}],
        },
        {
            "type": "paragraph",
            "content": [{"type": "text", "value": "x", "onclick": "steal()"}],
        },
        {
            "type": "paragraph",
            "content": [{"type": "text", "value": "x", "href": "javascript:1"}],
        },
    ):
        refused = _create(study, {"kind": "markdown:v1", "title": "Bad", "blocks": [unread]})
        assert refused.status_code == 422, refused.text

    def refusal(answer):
        return answer.status_code, answer.json()["detail"]["code"]

    assert refusal(_create(study, _markdown_spec(uuid4()))) == (404, "not_found")
    no_metric = _create(study, _timeseries_spec(study, metric_ids=[]))
    assert refusal(no_metric) == (422, "invalid_artifact_request")
    keyless = study.client.post("/api/artifacts", json={"spec": _markdown_spec()})
    assert refusal(keyless) == (422, "idempotency_key_required")

    artifact_id = _created_artifact(study, _markdown_spec())
    archive = f"/api/artifacts/{artifact_id}/archive"
    key = {"Idempotency-Key": str(uuid4())}
    assert refusal(study.client.post(archive, headers=key)) == (428, "precondition_required")
    stale = {**key, "If-Match": f'"artifact:{artifact_id}:99"'}
    assert refusal(study.client.post(archive, headers=stale)) == (412, "precondition_failed")

    unknown = uuid4()
    for path in (
        f"/api/artifacts/{unknown}",
        f"/api/artifacts/{unknown}/versions",
        f"/api/artifact-materializations/{unknown}",
        f"/api/artifact-materialization-requests/{unknown}",
    ):
        answer = study.client.get(path)
        assert answer.status_code == 404, path
        assert answer.json()["detail"] == {"code": "not_found"}, path

    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "false")
    spec = _timeseries_spec(study)
    disabled = _create(study, spec)
    assert disabled.status_code == 404
    assert disabled.json()["detail"]["capability"] == "artifacts"
    assert study.client.get("/api/artifacts").status_code == 200
    assert study.client.post("/api/artifacts/preview", json={"spec": spec}).status_code == 200


def test_a_narrative_keeps_the_evidence_it_cited(series_study):
    study = series_study
    chart_id = _created_artifact(study, _timeseries_spec(study))
    cited = _detail(study, chart_id)["head_materialization"]
    narrative_id = _created_artifact(study, _markdown_spec(cited["id"]))
    before = _detail(study, narrative_id)
    assert before["artifact"]["freshness"]["data_state"] == "fresh"
    assert before["head_materialization"]["payload"]["citations"] == [
        {
            "materialization_id": cited["id"],
            "artifact_id": str(chart_id),
            "version_id": cited["version_id"],
            "label": "Fig 1",
            "payload_hash": cited["payload_hash"],
        }
    ]

    versioned = _command(
        study, chart_id, "versions", {"spec": _timeseries_spec(study, point_budget=4)}
    )
    complete_materialization(study, versioned)
    archived = _command(study, chart_id, "archive")
    assert archived.status_code == 200, archived.text
    after = _detail(study, narrative_id)
    assert after["artifact"]["freshness"]["data_state"] == "unavailable"
    assert after["artifact"]["freshness"]["reasons"] == ["citation_removed"]
    for frozen in ("payload", "payload_hash"):
        assert after["head_materialization"][frozen] == before["head_materialization"][frozen]

    # Archiving removes no byte of an immutable payload, so a new citation still resolves.
    late = _detail(study, _created_artifact(study, _markdown_spec(cited["id"])))
    assert late["artifact"]["freshness"]["data_state"] == "unavailable"
    [citation] = late["head_materialization"]["payload"]["citations"]
    assert citation["materialization_id"] == cited["id"]


def test_the_listing_pages_searches_and_keeps_tied_rows(series_study):
    from app.db import database as database_module

    study = series_study
    for title in ("Methanol %_ chart", "Methanol AB chart", "Methanol %_ overlay"):
        _created_artifact(study, {**_timeseries_spec(study), "title": title})
    executed = []

    def page(**params):
        executed.clear()
        answer = study.client.get("/api/artifacts", params=params)
        assert answer.headers["Cache-Control"] == "private, no-store"
        return answer, len(executed)

    def record(conn, cursor, statement, parameters, context, executemany):
        executed.append(statement)

    event.listen(database_module.engine, "before_cursor_execute", record)
    try:
        whole, whole_queries = page(limit=100)
        first, first_queries = page(limit=2)
    finally:
        event.remove(database_module.engine, "before_cursor_execute", record)
    assert all(item["freshness"]["data_state"] == "fresh" for item in whole.json()["items"])
    assert whole_queries == first_queries <= 14
    cursor = first.json()["next_cursor"]
    second, _ = page(limit=2, cursor=cursor)
    assert (
        first.json()["items"] + second.json()["items"] == whole.json()["items"]
        and len(whole.json()["items"]) == 3
    )
    foreign, _ = page(limit=2, cursor=cursor, state="active")
    assert (foreign.status_code, foreign.json()) == (422, {"detail": {"code": "invalid_cursor"}})
    assert page(limit=101)[0].status_code == 422

    search = {"search": "mEtHaNoL %_", "freshness": "fresh", "limit": 1}
    found, _ = page(**search)
    assert [item["title"] for item in found.json()["items"]] == ["Methanol %_ overlay"]
    cursor = found.json()["next_cursor"]
    rest, _ = page(**search, cursor=cursor)
    assert [item["title"] for item in rest.json()["items"]] == ["Methanol %_ chart"]
    other_search, _ = page(**search | {"search": "methanol"}, cursor=cursor)
    assert other_search.json() == {"detail": {"code": "invalid_cursor"}}

    tied = sorted(uuid4() for _ in range(3))
    with Session(study.engine) as db, db.begin():
        db.execute(
            _INSERT_BARE_ARTIFACT,
            [
                {
                    "id": identity,
                    "workspace_id": DEVELOPMENT_SANDBOX_ID,
                    "title": "Tied artifact",
                    "created_at": datetime(2099, 1, 1, tzinfo=timezone.utc),
                    "principal_id": DEVELOPER_USER_ID,
                }
                for identity in tied
            ],
        )
    newest, _ = page(limit=2)
    following, _ = page(limit=2, cursor=newest.json()["next_cursor"])
    seen = [item["id"] for item in newest.json()["items"] + following.json()["items"]]
    assert seen[:3] == [str(identity) for identity in reversed(tied)]


def test_direct_sql_refuses_an_edge_its_manifest_cannot_own(artifact_study):
    study = artifact_study

    def manifest(spec):
        return _detail(study, _created_artifact(study, spec))["head_materialization"][
            "input_manifest"
        ]

    def edge(source, kind):
        return next(item for item in source["dependencies"] if item["edge_kind"] == kind)

    foreign_run = uuid4()
    with Session(study.engine) as db, db.begin():
        db.add(Run(id=foreign_run, workspace_id=COMPANY_HISTORY_ID, name="Foreign run"))
    chart = manifest(_timeseries_spec(study))
    # Each edge goes into a manifest that lacks it, so only the substituted column can fail.
    response = edge(manifest(_kpi_spec(study)), "response_result") | {"manifest_id": chart["id"]}
    source = edge(chart, "data_source") | {"manifest_id": manifest(_table_spec(study))["id"]}
    run = {
        "manifest_id": chart["id"],
        "edge_kind": "run",
        "run_id": str(foreign_run),
        "data_revision": 0,
    }
    columns = {column.name for column in ArtifactDependency.__table__.columns}

    def insert(row, **substituted):
        values = {
            key: value
            for key, value in row.items()
            if key in columns and key != "id" and value is not None
        }
        values |= {"ordinal": 900, "workspace_id": str(DEVELOPMENT_SANDBOX_ID)} | substituted
        with Session(study.engine) as db:
            db.execute(
                text(
                    f"INSERT INTO artifact_dependencies ({', '.join(values)})"
                    f" VALUES ({', '.join(':' + name for name in values)})"
                ),
                values,
            )
            db.rollback()

    insert(response)
    insert(source)
    for row, substituted, sqlstate, constraint in (
        (
            response,
            {"spec_version_id": str(uuid4())},
            "23503",
            "artifact_dependencies_spec_version_fkey",
        ),
        (source, {"source_sha256": None}, "23514", "chk_artifact_dep_shape"),
        (run, {}, "23503", "artifact_dependencies_run_fkey"),
        (
            run,
            {"workspace_id": str(COMPANY_HISTORY_ID)},
            "23503",
            "artifact_dependencies_manifest_fkey",
        ),
    ):
        with pytest.raises(IntegrityError) as refusal:
            insert(row, **substituted)
        assert refusal.value.orig.sqlstate == sqlstate
        assert refusal.value.orig.diag.constraint_name == constraint


def test_saved_evidence_keeps_the_run_label_it_was_captured_under(artifact_study):
    study = artifact_study
    saved = {
        _created_artifact(study, _timeseries_spec(study)): "series",
        _created_artifact(study, _kpi_spec(study)): "contributors",
    }
    captured = {
        artifact_id: _detail(study, artifact_id)["head_materialization"] for artifact_id in saved
    }
    for artifact_id, items in saved.items():
        assert {
            UUID(item["run_id"]): item["run_label"]
            for item in captured[artifact_id]["payload"][items]
        } == {run_id: f"Artifact run {index}" for index, run_id in enumerate(study.run_ids)}

    _rename_first_run(study)
    for artifact_id, items in saved.items():
        complete_materialization(study, _command(study, artifact_id, "refresh"))
        rebuilt = _detail(study, artifact_id)["head_materialization"]["payload"]
        assert {item["run_label"] for item in rebuilt[items]} == {"Renamed run", "Artifact run 1"}
        kept = study.client.get(f"/api/artifact-materializations/{captured[artifact_id]['id']}")
        assert kept.status_code == 200, kept.text
        assert kept.json()["payload"] == captured[artifact_id]["payload"]


def test_markdown_publishes_inline_or_not_at_all(series_study, monkeypatch):
    from app.services import artifacts as service

    study = series_study
    with monkeypatch.context() as patched:
        patched.setattr(service, "log_event", Mock(side_effect=RuntimeError("audit write failed")))
        with pytest.raises(RuntimeError, match="audit write failed"):
            _create(study, _markdown_spec())
    assert _counts(study.engine) == (0, 0, 0, 0)

    created = _create(study, _markdown_spec())
    assert created.status_code == 201, created.text
    assert created.json()["result"]["kind"] == "artifact"
    artifact_id = created.json()["result"]["id"]
    first = _detail(study, artifact_id)["head_materialization"]

    revised = {"spec": {**_markdown_spec(), "title": "Revised narrative"}}
    versioned = _command(study, artifact_id, "versions", revised)
    assert versioned.status_code == 200, versioned.text
    assert versioned.json()["result"]["kind"] == "artifact"
    head = _detail(study, artifact_id)["head_materialization"]
    assert head["id"] != first["id"]

    refreshed = _command(study, artifact_id, "refresh")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["result"]["kind"] == "artifact"
    assert _detail(study, artifact_id)["head_materialization"]["id"] == head["id"]
    assert study.client.get("/api/artifact-materialization-requests").json()["items"] == []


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
    complete_materialization(artifact_study, versioned)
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
    )
    complete_materialization(artifact_study, refreshed)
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


def _counts(engine):
    with Session(engine) as db:
        return tuple(
            db.query(model).count()
            for model in (Artifact, ArtifactVersion, ArtifactMaterialization, ArtifactDependency)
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


def _blocked(engine, statement, parameters):
    """Return the SQLSTATE a competing writer is refused with while the fence is held."""
    with Session(engine) as db:
        db.execute(text("SET lock_timeout = '500ms'"))
        with pytest.raises(OperationalError) as timed_out:
            db.execute(text(statement), parameters)
        db.rollback()
    return getattr(timed_out.value.orig, "sqlstate", None)


def test_the_input_fence_holds_the_response_spec_and_the_catalogue_epoch(
    artifact_study, inline_author, monkeypatch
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

    artifact_id = _created_artifact(series_study, _markdown_spec())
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
    )
    assert refreshed.status_code == 200, refreshed.text
    assert observed == {"open_request_transactions": 0, "held_slots": 0}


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


def test_two_commands_sharing_one_precondition_leave_the_loser_a_412(series_study, monkeypatch):
    from app.services import artifacts as service

    artifact_id = _created_artifact(series_study, _markdown_spec())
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
        assert db.get_one(Artifact, artifact_id).record_revision == 2


@pytest.fixture
def inline_author(series_study, api_client):
    """Use a delegated principal on a study to exercise synchronous publishing."""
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
