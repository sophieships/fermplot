"""Declaring and withdrawing a data source's clock alignment through HTTP and the database."""

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.kernel.wire import RECEIPT_ID_HEADER, REPLAYED_HEADER
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    DataSource,
    Run,
    ServicePrincipal,
    SourceClockAlignment,
    SourceProfile,
    SourceProfileRevision,
    UploadedFile,
    Workspace,
)
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    authorize_ingest_api_key,
    create_run,
    keyed,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration

DECLARE = "data_source.clock_alignment.declare"
WITHDRAW = "data_source.clock_alignment.withdraw"
RUN_ZERO = {"kind": "run_zero"}
RECORDED_LIST = (
    Path(__file__).resolve().parents[2] / "docs/contracts/fixtures/golden/run-data-sources.json"
)
RECORDED_LIST_UPDATE = "test-integration TEST_PATHS=tests/test_clock_alignment.py GOLDEN_UPDATE=1"
INSERT_ALIGNMENT = text(
    "INSERT INTO source_clock_alignments "
    "(workspace_id, run_id, data_source_id, kind, principal_id, actor_name, declared_at) "
    "VALUES (:workspace_id, :run_id, :data_source_id, 'run_zero', :principal_id, 'tester', now())"
)


@pytest.fixture
def headers(requires_postgres, monkeypatch, tmp_path):
    return {"X-Api-Key": prepare_ingest_env(monkeypatch, tmp_path)}


def _source(
    *,
    provenance: str | None = "relative_frame",
    workspace_id: UUID = INGEST_WORKSPACE_ID,
    run_id: UUID | None = None,
) -> UUID:
    with SessionLocal() as db:
        if run_id is None and workspace_id == INGEST_WORKSPACE_ID:
            run_id = UUID(create_run("clock alignment"))
        elif run_id is None:
            db.add(Workspace(id=workspace_id, slug=f"other-{workspace_id}", name="Other lab"))
            db.flush()
            run = Run(workspace_id=workspace_id, name="elsewhere", status="completed")
            db.add(run)
            db.flush()
            run_id = run.id
        source = DataSource(
            id=uuid4(),
            workspace_id=workspace_id,
            run_id=run_id,
            source_type="csv_upload",
            source_name="elapsed.csv",
            origin_provenance=provenance,
        )
        db.add(source)
        db.commit()
        return source.id


def _alignment(source_id: UUID) -> SourceClockAlignment | None:
    with SessionLocal() as db:
        return (
            db.query(SourceClockAlignment)
            .filter(SourceClockAlignment.data_source_id == source_id)
            .one_or_none()
        )


def _revision(source_id: UUID) -> int:
    with SessionLocal() as db:
        return db.get(Run, db.get(DataSource, source_id).run_id).data_revision


def _audits(source_id: UUID) -> list[AuditLog]:
    with SessionLocal() as db:
        return (
            db.query(AuditLog)
            .filter(AuditLog.target_type == "data_source", AuditLog.target_id == str(source_id))
            .order_by(AuditLog.id)
            .all()
        )


def _receipts(operation: str) -> list[CommandReceipt]:
    with SessionLocal() as db:
        return db.query(CommandReceipt).filter(CommandReceipt.operation == operation).all()


def _principal(headers: dict[str, str]) -> ServicePrincipal:
    import hashlib

    api_key_hash = hashlib.sha256(headers["X-Api-Key"].encode()).hexdigest()
    with SessionLocal() as db:
        return db.query(ServicePrincipal).filter_by(api_key_hash=api_key_hash).one()


def _declare(client, headers, source_id, body=RUN_ZERO, *, key: str | None = None):
    return client.put(
        f"/api/data-sources/{source_id}/clock-alignment", json=body, headers=keyed(headers, key)
    )


def _withdraw(client, headers, source_id, *, key: str | None = None):
    return client.delete(
        f"/api/data-sources/{source_id}/clock-alignment", headers=keyed(headers, key)
    )


def _untouched(source_id: UUID, operation: str) -> bool:
    return (
        _alignment(source_id) is None
        and _revision(source_id) == 0
        and _audits(source_id) == []
        and _receipts(operation) == []
    )


def test_declaring_records_who_and_when_and_moves_the_run_revision_once(client, headers):
    source_id = _source()

    response = _declare(client, headers, source_id)

    assert response.status_code == 200, response.text
    assert response.json()["result"] == {
        "kind": "data_source",
        "id": str(source_id),
        "data_revision": "1",
    }
    alignment, principal = _alignment(source_id), _principal(headers)
    assert (alignment.kind, alignment.principal_id, alignment.actor_name) == (
        "run_zero",
        principal.id,
        principal.name,
    )
    assert alignment.declared_at is not None
    assert alignment.workspace_id == INGEST_WORKSPACE_ID
    assert _revision(source_id) == 1
    (receipt,) = _receipts(DECLARE)
    assert response.headers[RECEIPT_ID_HEADER] == str(receipt.id)
    (audit,) = _audits(source_id)
    assert (audit.action, audit.workspace_id) == ("update", INGEST_WORKSPACE_ID)
    assert audit.before_json["clock_alignment"] is None
    assert audit.after_json["clock_alignment"] == {
        "id": str(alignment.id),
        "data_source_id": str(source_id),
        "kind": "run_zero",
        "principal_id": str(principal.id),
        "actor_name": principal.name,
        "declared_at": alignment.declared_at.isoformat(),
    }


def test_declaring_again_keeps_the_first_declaration(client, headers):
    source_id = _source()
    assert _declare(client, headers, source_id).status_code == 200
    first = _alignment(source_id)

    response = _declare(client, headers, source_id)

    assert response.status_code == 200, response.text
    assert response.json()["result"]["data_revision"] == "1"
    again = _alignment(source_id)
    assert (again.id, again.declared_at) == (first.id, first.declared_at)
    assert _revision(source_id) == 1
    assert len(_audits(source_id)) == 1


def test_withdrawing_deletes_the_alignment_and_moves_the_run_revision_once(client, headers):
    source_id = _source()
    assert _declare(client, headers, source_id).status_code == 200
    declared = _alignment(source_id)

    response = _withdraw(client, headers, source_id)

    assert response.status_code == 200, response.text
    assert response.json()["result"] == {
        "kind": "data_source",
        "id": str(source_id),
        "data_revision": "2",
    }
    assert _alignment(source_id) is None
    assert _revision(source_id) == 2
    assert len(_receipts(WITHDRAW)) == 1
    _, audit = _audits(source_id)
    assert audit.before_json["clock_alignment"]["id"] == str(declared.id)
    assert audit.after_json["clock_alignment"] is None


def test_withdrawing_an_unaligned_source_changes_nothing(client, headers):
    source_id = _source()

    response = _withdraw(client, headers, source_id)

    assert response.status_code == 200, response.text
    assert response.json()["result"]["data_revision"] == "0"
    assert _revision(source_id) == 0
    assert _audits(source_id) == []


def test_a_repeated_idempotency_key_replays_the_declaration(client, headers):
    source_id, key = _source(), str(uuid4())
    first = _declare(client, headers, source_id, key=key)

    replay = _declare(client, headers, source_id, key=key)

    assert replay.status_code == 200, replay.text
    assert replay.headers[REPLAYED_HEADER] == "true"
    assert replay.json() == first.json()
    assert _revision(source_id) == 1
    assert len(_audits(source_id)) == 1


def test_a_source_with_timestamps_cannot_be_aligned(client, headers):
    source_id = _source(provenance=None)

    response = _declare(client, headers, source_id)

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"code": "clock_alignment_requires_relative_frame"}
    assert _untouched(source_id, DECLARE)


@pytest.mark.parametrize(
    "body",
    [{"kind": "run_zero", "offset_hours": 2.5}, {"kind": "offset"}, {}],
    ids=["offset", "unknown-kind", "no-kind"],
)
def test_any_statement_other_than_run_zero_is_refused(client, headers, body):
    source_id = _source()

    response = _declare(client, headers, source_id, body)

    assert response.status_code == 422, response.text
    assert _untouched(source_id, DECLARE)


@pytest.mark.parametrize("write", [_declare, _withdraw], ids=["declare", "withdraw"])
def test_alignment_writes_below_technician_are_refused(client, headers, monkeypatch, write):
    source_id = _source()
    assert _declare(client, headers, source_id).status_code == 200
    declared = _alignment(source_id)
    viewer = f"alignment-viewer-{uuid4()}"
    authorize_ingest_api_key(monkeypatch, viewer, role="viewer")

    response = write(client, {"X-Api-Key": viewer}, source_id)

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == {"code": "workspace_permission_denied"}
    assert _alignment(source_id).id == declared.id
    assert _revision(source_id) == 1


@pytest.mark.parametrize("write", [_declare, _withdraw], ids=["declare", "withdraw"])
@pytest.mark.parametrize("hidden", ["other-workspace", "missing"])
def test_a_source_the_caller_cannot_see_is_not_found(client, headers, write, hidden):
    source_id = _source(workspace_id=uuid4()) if hidden == "other-workspace" else uuid4()

    response = write(client, headers, source_id)

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == {"code": "not_found"}
    assert _alignment(source_id) is None
    assert _receipts(DECLARE) == _receipts(WITHDRAW) == []


def test_a_declaration_without_an_idempotency_key_is_refused(client, headers):
    source_id = _source()

    response = client.put(
        f"/api/data-sources/{source_id}/clock-alignment", json=RUN_ZERO, headers=headers
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"code": "idempotency_key_required"}
    assert _untouched(source_id, DECLARE)


def test_a_withdrawal_without_an_idempotency_key_is_refused(client, headers):
    source_id = _source()
    assert _declare(client, headers, source_id).status_code == 200
    declared = _alignment(source_id)

    response = client.delete(f"/api/data-sources/{source_id}/clock-alignment", headers=headers)

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"code": "idempotency_key_required"}
    assert _alignment(source_id).id == declared.id
    assert _revision(source_id) == 1
    assert len(_audits(source_id)) == 1
    assert _receipts(WITHDRAW) == []


def _run_of(source_id: UUID) -> UUID:
    with SessionLocal() as db:
        return db.get(DataSource, source_id).run_id


def _listed(client, headers, run_id: UUID) -> dict[str, dict]:
    response = client.get(f"/api/runs/{run_id}/data-sources", headers=headers)
    assert response.status_code == 200, response.text
    return {row["id"]: row for row in response.json()["data_sources"]}


def test_the_run_lists_each_source_with_whether_it_can_be_aligned(client, headers):
    elapsed = _source()
    run_id = _run_of(elapsed)
    stamped = _source(provenance=None, run_id=run_id)
    _source(provenance="relative_frame")

    listed = _listed(client, headers, run_id)

    assert set(listed) == {str(elapsed), str(stamped)}
    assert listed[str(elapsed)]["origin_provenance"] == "relative_frame"
    assert listed[str(stamped)]["origin_provenance"] is None
    assert listed[str(elapsed)]["clock_alignment"] is None
    assert listed[str(stamped)]["clock_alignment"] is None


def test_the_run_lists_the_declared_alignment_until_it_is_withdrawn(client, headers):
    source_id = _source()
    run_id = _run_of(source_id)
    other = _source(run_id=run_id)
    assert _declare(client, headers, source_id).status_code == 200
    alignment, principal = _alignment(source_id), _principal(headers)

    declared = _listed(client, headers, run_id)

    assert declared[str(source_id)]["clock_alignment"] == {
        "kind": "run_zero",
        "actor_name": principal.name,
        "declared_at": alignment.declared_at.isoformat().replace("+00:00", "Z"),
    }
    assert declared[str(other)]["clock_alignment"] is None

    assert _withdraw(client, headers, source_id).status_code == 200

    assert _listed(client, headers, run_id)[str(source_id)]["clock_alignment"] is None


def test_a_viewer_reads_the_alignment(client, headers, monkeypatch):
    source_id = _source()
    assert _declare(client, headers, source_id).status_code == 200
    viewer = f"alignment-reader-{uuid4()}"
    authorize_ingest_api_key(monkeypatch, viewer, role="viewer")

    listed = _listed(client, {"X-Api-Key": viewer}, _run_of(source_id))

    assert listed[str(source_id)]["clock_alignment"]["kind"] == "run_zero"


def _recorded_run() -> UUID:
    """Build a run whose sources cover each shape the list answers, under fixed ids and times."""
    run_id = UUID("11111111-1111-4111-8111-111111111111")
    elapsed = UUID("22222222-2222-4222-8222-222222222222")
    moment = datetime(2026, 11, 15, 10, 0, tzinfo=timezone.utc)
    with SessionLocal() as db:
        db.add(
            Run(id=run_id, workspace_id=INGEST_WORKSPACE_ID, name="recorded", status="completed")
        )
        upload = UploadedFile(
            id=UUID("55555555-5555-4555-8555-555555555555"),
            workspace_id=INGEST_WORKSPACE_ID,
            filename="elapsed.csv",
            file_size=1,
        )
        profile = SourceProfile(
            id=UUID("66666666-6666-4666-8666-666666666666"),
            workspace_id=INGEST_WORKSPACE_ID,
            name="Plate reader",
            created_by="user:a@b.c",
        )
        db.add_all([upload, profile])
        db.flush()
        revision = SourceProfileRevision(
            id=UUID("77777777-7777-4777-8777-777777777777"),
            workspace_id=INGEST_WORKSPACE_ID,
            profile_id=profile.id,
            revision_number=1,
            body='{"layout":{}}',
            proposed_by="user:a@b.c",
            example_sha256="a" * 64,
        )
        db.add(revision)
        db.flush()
        revision.state = "approved"
        revision.decided_by = "user:a@b.c"
        revision.decided_at = moment
        revision.approved_preview_digest = "b" * 64
        db.flush()
        db.add_all(
            [
                DataSource(
                    id=elapsed,
                    workspace_id=INGEST_WORKSPACE_ID,
                    run_id=run_id,
                    uploaded_file_id=upload.id,
                    source_type="csv_upload",
                    source_name="elapsed.csv",
                    origin_provenance="relative_frame",
                    created_at=moment,
                ),
                DataSource(
                    id=UUID("33333333-3333-4333-8333-333333333333"),
                    workspace_id=INGEST_WORKSPACE_ID,
                    run_id=run_id,
                    source_type="csv_upload",
                    source_name="reader.csv",
                    source_profile_revision_id=revision.id,
                    channel_rules_revision_id=revision.id,
                    created_at=moment.replace(minute=1),
                ),
                DataSource(
                    id=UUID("44444444-4444-4444-8444-444444444444"),
                    workspace_id=INGEST_WORKSPACE_ID,
                    run_id=run_id,
                    source_type="csv_upload",
                    source_kind="assay",
                    created_at=moment.replace(minute=2),
                ),
            ]
        )
        db.flush()
        db.add(
            SourceClockAlignment(
                workspace_id=INGEST_WORKSPACE_ID,
                run_id=run_id,
                data_source_id=elapsed,
                kind="run_zero",
                principal_id=uuid4(),
                actor_name="Tech",
                declared_at=moment.replace(minute=30),
            )
        )
        db.commit()
    return run_id


def test_the_recorded_run_data_sources_payload_is_what_the_run_lists(client, headers, golden):
    response = client.get(f"/api/runs/{_recorded_run()}/data-sources", headers=headers)

    assert response.status_code == 200, response.text
    golden(
        RECORDED_LIST,
        json.dumps(response.json(), indent=2, sort_keys=True) + "\n",
        RECORDED_LIST_UPDATE,
    )


@pytest.mark.parametrize("hidden", ["other-workspace", "missing"])
def test_a_run_the_caller_cannot_see_lists_no_sources(client, headers, hidden):
    run_id = _run_of(_source(workspace_id=uuid4())) if hidden == "other-workspace" else uuid4()

    response = client.get(f"/api/runs/{run_id}/data-sources", headers=headers)

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == {"code": "not_found"}


def _insert_alignment(source_id: UUID, **overrides) -> None:
    with SessionLocal() as db:
        source = db.get(DataSource, source_id)
        db.execute(
            INSERT_ALIGNMENT,
            {
                "workspace_id": source.workspace_id,
                "run_id": source.run_id,
                "data_source_id": source.id,
                "principal_id": uuid4(),
                **overrides,
            },
        )
        db.commit()


def test_the_database_refuses_an_alignment_on_a_source_with_timestamps(headers):
    source_id = _source(provenance=None)

    with pytest.raises(IntegrityError) as refused:
        _insert_alignment(source_id)

    assert refused.value.orig.sqlstate == "23514"


@pytest.mark.parametrize("column", ["workspace_id", "run_id"])
def test_the_database_refuses_an_alignment_outside_its_sources_lineage(headers, column):
    source_id, elsewhere = _source(), _source(workspace_id=uuid4())
    with SessionLocal() as db:
        foreign = getattr(db.get(DataSource, elsewhere), column)

    with pytest.raises(IntegrityError) as refused:
        _insert_alignment(source_id, **{column: foreign})

    assert refused.value.orig.sqlstate == "23503"


def test_the_database_keeps_an_aligned_source_in_its_relative_frame(headers):
    source_id = _source()
    _insert_alignment(source_id)

    with pytest.raises(IntegrityError) as refused:
        with SessionLocal() as db:
            db.execute(
                text("UPDATE data_sources SET origin_provenance = NULL WHERE id = :id"),
                {"id": source_id},
            )
            db.commit()

    assert refused.value.orig.sqlstate == "23514"
