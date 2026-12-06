"""Authority, receipts and audit for opening amount declaration commands."""

from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.domain import (
    AuditLog,
    CommandReceipt,
    Role,
    Run,
    RunOpeningAmount,
    WorkspaceMembership,
)
from tests.response_fixtures import _experiment_with_runs
from tests.response_fixtures import responses as responses
from tests.unit_resolution_support import keyed

pytestmark = pytest.mark.integration

ZERO = {"species": "product", "reason": "No product in the starting medium."}


@pytest.mark.parametrize("scope", ["runs", "experiments"])
def test_removal_requires_a_key_and_scientist_and_hides_missing_declarations(responses, scope):
    client, engine, actor, _ = responses
    experiment, (run,), _ = _experiment_with_runs(client, engine, runs=1)
    path = f"/api/{scope}/{run if scope == 'runs' else experiment}/opening-amounts/product"
    missing = client.delete(path, headers=keyed({}))
    assert (missing.status_code, missing.json()) == (404, {"detail": {"code": "not_found"}})
    assert client.delete(path).json()["detail"]["code"] == "idempotency_key_required"
    declared = client.put(path.removesuffix("/product"), headers=keyed({}), json=ZERO)
    assert declared.status_code == 200, declared.text
    with Session(engine) as db:
        member = db.scalars(
            select(WorkspaceMembership).where(
                WorkspaceMembership.user_id == actor.id,
                WorkspaceMembership.workspace_id == actor.active_workspace.id,
            )
        ).one()
        member.role_id = db.scalars(select(Role.id).where(Role.name == "viewer")).one()
        db.commit()
    refused = client.delete(path, headers=keyed({}))
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "workspace_permission_denied"


def test_a_bulk_declaration_records_three_runs_in_one_replayable_receipt(responses):
    client, engine, actor, _ = responses
    experiment, runs, unrelated = _experiment_with_runs(client, engine, runs=3)
    path = f"/api/experiments/{experiment}/opening-amounts"
    headers = keyed({})
    with Session(engine) as db:
        before = {run: db.get_one(Run, run).data_revision for run in [*runs, unrelated]}
    first = client.put(path, headers=headers, json=ZERO)
    replay = client.put(path, headers=headers, json=ZERO)
    assert first.status_code == replay.status_code == 200, first.text
    assert replay.json() == first.json()
    assert replay.headers["Command-Replayed"] == "true"
    with Session(engine) as db:
        rows = db.scalars(select(RunOpeningAmount)).all()
        assert {row.run_id for row in rows} == set(runs)
        assert {row.reason for row in rows} == {ZERO["reason"]}
        assert {row.principal_id for row in rows} == {actor.id}
        assert len({row.declared_at for row in rows}) == 1
        assert (
            db.scalar(
                select(func.count())
                .select_from(CommandReceipt)
                .where(CommandReceipt.idempotency_key == headers["Idempotency-Key"])
            )
            == 1
        )
        assert db.get_one(Run, unrelated).data_revision == before[unrelated]
        assert all(db.get_one(Run, run).data_revision == before[run] + 1 for run in runs)
        audits = db.scalars(
            select(AuditLog).where(AuditLog.target_id.in_(list(map(str, runs))))
        ).all()
        assert len(audits) == 3
        assert {audit.receipt_id for audit in audits} == {UUID(first.json()["receipt_id"])}
        for audit in audits:
            assert audit.after_json is not None
            assert audit.after_json["reason"] == ZERO["reason"]


def test_a_bulk_declaration_refuses_an_archived_run_without_partial_writes(responses):
    client, engine, *_ = responses
    experiment, runs, _ = _experiment_with_runs(client, engine, runs=3)
    with Session(engine) as db:
        db.get_one(Run, runs[-1]).status = "archived"
        db.commit()
        before = {run: db.get_one(Run, run).data_revision for run in runs}
    headers = keyed({})
    result = client.put(
        f"/api/experiments/{experiment}/opening-amounts", headers=headers, json=ZERO
    )
    assert result.status_code == 409, result.text
    assert result.json()["detail"]["run_id"] == str(runs[-1])
    with Session(engine) as db:
        assert not db.scalars(select(RunOpeningAmount)).all()
        assert (
            db.scalar(
                select(func.count())
                .select_from(CommandReceipt)
                .where(CommandReceipt.idempotency_key == headers["Idempotency-Key"])
            )
            == 0
        )
        assert {run: db.get_one(Run, run).data_revision for run in runs} == before


def test_experiment_removal_refuses_an_archived_run_without_partial_writes(responses):
    client, engine, *_ = responses
    experiment, runs, _ = _experiment_with_runs(client, engine, runs=2)
    path = f"/api/experiments/{experiment}/opening-amounts"
    declared = client.put(path, headers=keyed({}), json=ZERO)
    assert declared.status_code == 200, declared.text
    with Session(engine) as db:
        db.get_one(Run, runs[-1]).status = "archived"
        db.commit()
        before = {run: db.get_one(Run, run).data_revision for run in runs}
    refused = client.delete(f"{path}/product", headers=keyed({}))
    assert (refused.status_code, refused.json()) == (
        409,
        {"detail": {"code": "opening_amount_run_archived", "run_id": str(runs[-1])}},
    )
    with Session(engine) as db:
        assert {row.run_id for row in db.scalars(select(RunOpeningAmount))} == set(runs)
        assert {run: db.get_one(Run, run).data_revision for run in runs} == before


def test_an_updated_reason_retains_the_previous_declaration(responses):
    client, engine, *_ = responses
    _, (run,), _ = _experiment_with_runs(client, engine, runs=1)
    path = f"/api/runs/{run}/opening-amounts"
    first = client.put(path, headers=keyed({}), json=ZERO)
    assert first.status_code == 200, first.text
    (before,) = client.get(path).json()
    changed = client.put(
        path, headers=keyed({}), json={**ZERO, "reason": "Verified in the lab log."}
    )
    assert changed.status_code == 200, changed.text
    (after,) = client.get(path).json()
    assert after["id"] == before["id"]
    with Session(engine) as db:
        audit = db.scalars(
            select(AuditLog).where(
                AuditLog.target_id == str(run),
                AuditLog.after_json["reason"].astext == after["reason"],
            )
        ).one()
        assert audit.before_json == before
        assert audit.after_json == after
