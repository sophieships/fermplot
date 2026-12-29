"""Unit and integration tests for audit change-reason infrastructure."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from uuid import uuid4

import psycopg
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api import command_routes
from app.api.endpoints.audit import get_audit_logs, get_workspace_audit_logs
from app.models.domain import AuditAction, AuditLog, ChangeReason, TargetType, Workspace
from app.schemas.audit import (
    AuditLogEntry,
    ChangeReasonPayload,
    OptionalChangeReasonPayload,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.audit import (
    AUDIT_EXPORT_FIELDS,
    audit_log_export_payload,
    log_event,
    stage_required_audit,
)
from app.services.audit_context import AuditContext
from app.services.command_receipts import (
    CommandContext,
    CommandRequest,
    CommandResult,
)
from tests.migration_fixtures import _alembic, prepared_target


@pytest.fixture
def audit_engine(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    yield engine
    engine.dispose()


async def _streaming_body(response) -> str:
    chunks: list[bytes] = []
    async for chunk in response.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    return b"".join(chunks).decode()


def _workspace_admin(workspace_id) -> Principal:
    access = WorkspaceAccess(
        id=workspace_id,
        slug="reason-ws",
        name="Reason Workspace",
        role="admin",
    )
    return Principal(
        id=uuid4(),
        display_name="workspace-admin",
        principal_type="user",
        roles=["admin"],
        workspaces=[access],
        active_workspace=access,
    )


def _platform_admin() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="platform-admin",
        principal_type="service",
        roles=["admin"],
        platform_roles=["admin"],
    )


@pytest.mark.parametrize(
    "reason",
    [
        "correction",
        "recalibration",
        "data_curation",
        "protocol_update",
        "cleanup",
    ],
)
def test_change_reason_payload_accepts_non_other_reasons_without_note(reason: str):
    required_model = ChangeReasonPayload(change_reason=reason)
    optional_model = OptionalChangeReasonPayload(change_reason=reason)

    assert required_model.change_reason == ChangeReason(reason)
    assert required_model.change_reason_note is None
    assert optional_model.change_reason == ChangeReason(reason)
    assert optional_model.change_reason_note is None


def test_change_reason_payload_strips_note_and_normalizes_blank_to_none():
    padded = ChangeReasonPayload(
        change_reason="correction",
        change_reason_note="  Fixed pH offset after re-check  ",
    )
    assert padded.change_reason_note == "Fixed pH offset after re-check"

    blank = ChangeReasonPayload(change_reason="cleanup", change_reason_note="   \t\n  ")
    assert blank.change_reason_note is None

    max_padded = ChangeReasonPayload(
        change_reason="other",
        change_reason_note=f"  {'x' * 500}  ",
    )
    assert max_padded.change_reason_note == "x" * 500


@pytest.mark.parametrize(
    ("model_cls", "payload"),
    [
        pytest.param(ChangeReasonPayload, {}, id="required_missing_reason"),
        pytest.param(ChangeReasonPayload, {"change_reason": "bogus"}, id="invalid_reason"),
        pytest.param(ChangeReasonPayload, {"change_reason": "other"}, id="other_missing_note"),
        pytest.param(
            ChangeReasonPayload,
            {"change_reason": "other", "change_reason_note": "   "},
            id="other_blank_note",
        ),
        pytest.param(
            OptionalChangeReasonPayload,
            {"change_reason": "other", "change_reason_note": ""},
            id="optional_other_empty_note",
        ),
        pytest.param(
            OptionalChangeReasonPayload,
            {"change_reason": None, "change_reason_note": "orphan explanation"},
            id="note_without_reason",
        ),
        pytest.param(
            ChangeReasonPayload,
            {"change_reason": "correction", "change_reason_note": "a" * 501},
            id="note_exceeds_500_chars",
        ),
    ],
)
def test_change_reason_payload_rejects_invalid_combinations(model_cls, payload: dict[str, object]):
    with pytest.raises(ValidationError):
        model_cls.model_validate(payload)


def test_optional_change_reason_payload_allows_empty_payload():
    model = OptionalChangeReasonPayload()
    assert model.change_reason is None
    assert model.change_reason_note is None


@pytest.mark.integration
@pytest.mark.core
def test_log_event_and_stage_required_audit_persist_change_reason_from_context_and_args(
    audit_engine,
):
    ctx = AuditContext(
        actor_name="scientist@lab.org",
        source="http",
        change_reason=ChangeReason.RECALIBRATION,
        change_reason_note="Two-point buffer drift",
    )

    with Session(audit_engine) as db:
        assert log_event(
            db,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN_CALIBRATION,
            target_id="cal-1",
        )
        audit_id = stage_required_audit(
            db,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id="run-1",
            change_reason=ChangeReason.CLEANUP,
        )
        db.commit()

    with Session(audit_engine) as db:
        from_context, from_args = db.query(AuditLog).order_by(AuditLog.id).all()
    assert from_context.change_reason == "recalibration"
    assert from_context.change_reason_note == "Two-point buffer drift"
    assert from_args.id == audit_id
    assert from_args.change_reason == "cleanup"
    assert from_args.change_reason_note is None


def test_log_event_rejects_invalid_change_reason_combinations():
    session = Session()
    ctx = AuditContext.test("scientist")

    with pytest.raises(ValueError, match="change_reason_note cannot be set without change_reason"):
        log_event(
            session,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id="run-1",
            change_reason_note="orphan",
        )

    with pytest.raises(ValueError, match="change_reason_note is required"):
        log_event(
            session,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id="run-1",
            change_reason=ChangeReason.OTHER,
        )

    with pytest.raises(ValueError, match="at most 500"):
        log_event(
            session,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id="run-1",
            change_reason=ChangeReason.CORRECTION,
            change_reason_note="x" * 501,
        )


@pytest.mark.integration
@pytest.mark.core
def test_run_scoped_command_plumbs_change_reason_from_kwargs_and_command_body(
    http_request, audit_engine
):
    workspace_id = uuid4()
    actor = _workspace_admin(workspace_id)
    request = http_request("PATCH", "/api/runs/run-1")

    with Session(audit_engine) as db:
        db.add(Workspace(id=workspace_id, slug="reason-ws", name="Reason Workspace"))
        db.commit()

        def _handler(context: CommandContext) -> CommandResult:
            log_event(
                db,
                ctx=context.audit,
                action=AuditAction.UPDATE,
                target_type=TargetType.RUN,
                target_id="run-1",
                workspace_id=context.workspace_id,
            )
            return CommandResult(
                status_code=200,
                result_kind="run",
                result_id=uuid4(),
                record_revision=1,
                context_revision=None,
            )

        def run(key: str, body: dict[str, object], **reasons) -> None:
            command_routes.run_scoped_command(
                request,
                db,
                actor,
                CommandRequest(operation="run.update", idempotency_key=key, path={}, body=body),
                handler=_handler,
                check_visibility=lambda: None,
                minimum_role="scientist",
                capability=None,
                **reasons,
            )

        run(
            "k1",
            {},
            change_reason=ChangeReason.PROTOCOL_UPDATE,
            change_reason_note="  Updated feed schedule  ",
        )
        run("k2", {"change_reason": "other", "change_reason_note": "  Manual sensor swap  "})
        run("k3", {})

    with Session(audit_engine) as db:
        rows = db.query(AuditLog).order_by(AuditLog.id).all()
    assert [(row.change_reason, row.change_reason_note) for row in rows] == [
        ("protocol_update", "Updated feed schedule"),
        ("other", "Manual sensor swap"),
        (None, None),
    ]


@pytest.mark.integration
@pytest.mark.core
@pytest.mark.asyncio
async def test_audit_query_filter_and_exports_include_change_reason_columns(
    http_request, audit_engine
):
    workspace_id = uuid4()
    ws_admin = _workspace_admin(workspace_id)
    platform_admin = _platform_admin()
    event_time = datetime(2026, 9, 12, 10, 0, tzinfo=timezone.utc)

    with Session(audit_engine) as db:
        db.add(Workspace(id=workspace_id, slug="reason-ws", name="Reason Workspace"))
        db.flush()
        db.add_all(
            [
                AuditLog(
                    event_time=event_time,
                    actor="alice@lab.org",
                    action=AuditAction.UPDATE.value,
                    target_type=TargetType.RUN.value,
                    target_id="run-corrected",
                    workspace_id=workspace_id,
                    change_reason=ChangeReason.CORRECTION.value,
                    change_reason_note="Fixed inoculation timestamp",
                ),
                AuditLog(
                    event_time=event_time,
                    actor="bob@lab.org",
                    action=AuditAction.UPDATE.value,
                    target_type=TargetType.RUN.value,
                    target_id="run-other",
                    workspace_id=workspace_id,
                    change_reason=ChangeReason.OTHER.value,
                    change_reason_note="Replaced dissolved oxygen probe",
                ),
                AuditLog(
                    event_time=event_time,
                    actor="carol@lab.org",
                    action=AuditAction.CREATE.value,
                    target_type=TargetType.RUN.value,
                    target_id="run-legacy",
                    workspace_id=workspace_id,
                ),
            ]
        )
        db.commit()

        filtered = get_workspace_audit_logs(
            request=http_request("GET", "/api/workspace-audit-logs"),
            actor_filter=None,
            action=None,
            target_type=None,
            target_id=None,
            from_date=None,
            to_date=None,
            limit=50,
            offset=0,
            response_format=None,
            change_reason=ChangeReason.CORRECTION,
            actor=ws_admin,
            db=db,
        )
        assert filtered.total == 1
        entry = filtered.logs[0]
        assert isinstance(entry, AuditLogEntry)
        assert entry.target_id == "run-corrected"
        assert entry.change_reason is ChangeReason.CORRECTION
        assert entry.change_reason_note == "Fixed inoculation timestamp"

        csv_response = get_audit_logs(
            request=http_request("GET", "/api/audit-logs"),
            actor_filter=None,
            action=None,
            target_type=None,
            target_id=None,
            from_date=None,
            to_date=None,
            limit=50,
            offset=0,
            response_format="csv",
            change_reason=ChangeReason.OTHER,
            actor=platform_admin,
            db=db,
        )
        jsonl_response = get_workspace_audit_logs(
            request=http_request("GET", "/api/workspace-audit-logs"),
            actor_filter=None,
            action=None,
            target_type=TargetType.RUN,
            target_id=None,
            from_date=None,
            to_date=None,
            limit=50,
            offset=0,
            response_format="jsonl",
            change_reason=None,
            actor=ws_admin,
            db=db,
        )

    csv_body = await _streaming_body(csv_response)
    reader = csv.DictReader(io.StringIO(csv_body))
    assert reader.fieldnames == list(AUDIT_EXPORT_FIELDS)
    csv_rows = list(reader)
    assert len(csv_rows) == 1
    assert csv_rows[0]["target_id"] == "run-other"
    assert csv_rows[0]["change_reason"] == "other"
    assert csv_rows[0]["change_reason_note"] == "Replaced dissolved oxygen probe"

    jsonl_rows = [json.loads(line) for line in (await _streaming_body(jsonl_response)).splitlines()]
    by_target = {row["target_id"]: row for row in jsonl_rows}
    assert by_target["run-corrected"]["change_reason"] == "correction"
    assert by_target["run-corrected"]["change_reason_note"] == "Fixed inoculation timestamp"
    assert by_target["run-legacy"]["change_reason"] is None
    assert by_target["run-legacy"]["change_reason_note"] is None

    with Session(audit_engine) as db:
        export_row = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == AuditAction.EXPORT.value,
                AuditLog.target_id == "audit_logs",
            )
            .one()
        )
        assert export_row.after_json is not None
        assert export_row.after_json["change_reason"] == "other"


def test_audit_log_export_payload_includes_change_reason_fields():
    log = AuditLog(
        id=9,
        event_time=datetime(2026, 9, 12, 10, 0, tzinfo=timezone.utc),
        actor="alice@lab.org",
        action=AuditAction.UPDATE.value,
        target_type=TargetType.RUN.value,
        target_id="run-9",
        change_reason=ChangeReason.DATA_CURATION.value,
        change_reason_note="Excluded calibration spike",
    )
    payload = audit_log_export_payload(log)
    assert payload["change_reason"] == "data_curation"
    assert payload["change_reason_note"] == "Excluded calibration spike"
    assert set(payload.keys()) == set(AUDIT_EXPORT_FIELDS)


@pytest.mark.integration
def test_audit_change_reason_check_constraints_in_postgres(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    insert_sql = text(
        """
        INSERT INTO audit_logs (
            actor, action, target_type, target_id, change_reason, change_reason_note
        )
        VALUES ('pg-test', 'update', 'run', 'run-pg', :reason, :note)
        """
    )
    try:
        with engine.begin() as conn:
            for reason, note in (
                (None, None),
                ("correction", None),
                ("correction", "Adjusted start time"),
                ("recalibration", None),
                ("data_curation", "Masked foam spike"),
                ("protocol_update", None),
                ("cleanup", "a" * 500),
                ("other", "Manual override after probe swap"),
            ):
                conn.execute(insert_sql, {"reason": reason, "note": note})

        for reason, note, expected_constraint in (
            ("invalid_reason", None, "chk_audit_logs_change_reason"),
            (None, "orphan note", "chk_audit_logs_change_reason_note"),
            ("correction", "", "chk_audit_logs_change_reason_note"),
            ("correction", "   ", "chk_audit_logs_change_reason_note"),
            ("correction", "a" * 501, "chk_audit_logs_change_reason_note"),
            ("other", None, "chk_audit_logs_change_reason_note"),
            ("other", "   ", "chk_audit_logs_change_reason_note"),
        ):
            with pytest.raises(IntegrityError) as exc_info:
                with engine.begin() as conn:
                    conn.execute(insert_sql, {"reason": reason, "note": note})
            orig = exc_info.value.orig
            assert isinstance(orig, psycopg.errors.CheckViolation)
            assert orig.sqlstate == "23514"
            assert orig.diag.constraint_name == expected_constraint
    finally:
        engine.dispose()


@pytest.mark.integration
def test_migration_0184_audit_change_reason_upgrade_and_downgrade_round_trip(guarded_database):
    previous = "drop_measurement_rows_20261228"
    current = "audit_change_reason_20261228"
    target = prepared_target(guarded_database, "audit_reason_0184", previous)
    engine = create_engine(target.migration_database_url)

    def _columns(conn) -> set[str]:
        return set(
            conn.execute(
                text(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'audit_logs'
                      AND column_name IN ('change_reason', 'change_reason_note')
                    """
                )
            ).scalars()
        )

    def _constraints(conn) -> set[str]:
        return set(
            conn.execute(
                text(
                    """
                    SELECT conname
                    FROM pg_constraint
                    WHERE conrelid = 'public.audit_logs'::regclass
                      AND conname IN (
                          'chk_audit_logs_change_reason',
                          'chk_audit_logs_change_reason_note'
                      )
                    """
                )
            ).scalars()
        )

    try:
        with engine.connect() as conn:
            assert _columns(conn) == set()
            assert _constraints(conn) == set()

        upgraded = _alembic(target, "upgrade", current)
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as conn:
            assert _columns(conn) == {"change_reason", "change_reason_note"}
            assert _constraints(conn) == {
                "chk_audit_logs_change_reason",
                "chk_audit_logs_change_reason_note",
            }

        downgraded = _alembic(target, "downgrade", previous)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.connect() as conn:
            assert _columns(conn) == set()
            assert _constraints(conn) == set()

        reupgraded = _alembic(target, "upgrade", current)
        assert reupgraded.returncode == 0, reupgraded.stderr
        with engine.connect() as conn:
            assert _columns(conn) == {"change_reason", "change_reason_note"}
    finally:
        engine.dispose()
