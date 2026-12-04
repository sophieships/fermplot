"""Calibration constraints, run deletion and the audit target across revisions."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _alembic, _audit_rows, _refused
from tests.migration_fixtures import migration_database as migration_database

pytestmark = pytest.mark.integration

PREVIOUS = "solution_additions_20261202_01"
REVISION = "run_calibrations_20261202_01"

_DECLARE = (
    "INSERT INTO run_calibrations (id, workspace_id, run_id, metric_id, g_per_l_per_unit, "
    "note, principal_id, actor_name, declared_at) "
    "SELECT :id, :workspace, :run, id, :factor, :note, :principal, 'tester', now() "
    "FROM measurement_types WHERE code = 'calibration_test_od'"
)
_AUDIT = (
    "INSERT INTO audit_logs (actor, action, target_type, target_id) "
    "VALUES ('tester', 'create', :target, :id)"
)


@pytest.fixture
def calibration_database(migration_database):
    target, engine = migration_database
    before = _alembic(target, "upgrade", PREVIOUS)
    assert before.returncode == 0, before.stderr
    run_id = uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO measurement_types (code, name, quantity_kind, species) "
                "VALUES ('calibration_test_od', 'Calibration test OD', 'optical_density', 'biomass')"
            )
        )
        workspace = connection.execute(
            text(
                "INSERT INTO runs (id, workspace_id, name, status) "
                "SELECT :run, id, 'Calibration run', 'completed' FROM workspaces ORDER BY slug "
                "LIMIT 1 RETURNING workspace_id"
            ),
            {"run": run_id},
        ).scalar_one()
    upgrade = _alembic(target, "upgrade", REVISION)
    assert upgrade.returncode == 0, upgrade.stderr
    return (
        target,
        engine,
        {
            "id": uuid4(),
            "workspace": workspace,
            "run": run_id,
            "principal": uuid4(),
            "factor": 0.35,
            "note": "Lab curve",
        },
    )


def test_the_database_enforces_calibration_values_and_run_ownership(calibration_database):
    _, engine, declaration = calibration_database
    with engine.begin() as connection:
        assert connection.execute(text("SELECT count(*) FROM run_calibrations")).scalar_one() == 0
        connection.execute(text(_DECLARE), declaration)
        other_workspace = uuid4()
        connection.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, 'other', 'Other')"),
            {"id": other_workspace},
        )
        other_run = uuid4()
        connection.execute(
            text(
                "INSERT INTO runs (id, workspace_id, name, status) "
                "VALUES (:run, :workspace, 'Other run', 'completed')"
            ),
            {"run": other_run, "workspace": declaration["workspace"]},
        )

    for factor in (0, -0.35, float("inf"), float("nan")):
        assert _refused(
            engine, _DECLARE, {**declaration, "id": uuid4(), "run": other_run, "factor": factor}
        ) == ("23514", "chk_run_calibrations_factor")
    for note in ("   ", "a" * 501):
        assert _refused(
            engine, _DECLARE, {**declaration, "id": uuid4(), "run": other_run, "note": note}
        ) == ("23514", "chk_run_calibrations_note")
    assert _refused(engine, _DECLARE, {**declaration, "id": uuid4()}) == (
        "23505",
        "uq_run_calibrations_run_metric",
    )
    assert _refused(
        engine,
        _DECLARE,
        {**declaration, "id": uuid4(), "run": other_run, "workspace": other_workspace},
    ) == ("23503", "run_calibrations_run_id_fkey")

    with engine.begin() as connection:
        connection.execute(text("DELETE FROM runs WHERE id = :run"), declaration)
        assert connection.execute(text("SELECT count(*) FROM run_calibrations")).scalar_one() == 0


def test_downgrade_removes_calibration_audits_and_upgrade_admits_new_ones(calibration_database):
    target, engine, declaration = calibration_database
    calibration_audit = {"target": "run_calibration", "id": str(declaration["id"])}
    addition_audit = {"target": "run_solution_addition", "id": str(uuid4())}
    with engine.begin() as connection:
        connection.execute(text(_DECLARE), declaration)
        connection.execute(text(_AUDIT), [calibration_audit, addition_audit])

    downgrade = _alembic(target, "downgrade", PREVIOUS)
    assert downgrade.returncode == 0, downgrade.stderr
    assert [(row.target_type, row.target_id) for row in _audit_rows(engine)] == [
        ("run_solution_addition", addition_audit["id"])
    ]
    assert _refused(engine, _AUDIT, calibration_audit) == (
        "23514",
        "audit_logs_target_type_check",
    )

    upgrade = _alembic(target, "upgrade", REVISION)
    assert upgrade.returncode == 0, upgrade.stderr
    with engine.begin() as connection:
        assert connection.execute(text("SELECT count(*) FROM run_calibrations")).scalar_one() == 0
        connection.execute(text(_AUDIT), calibration_audit)
    assert [(row.target_type, row.target_id) for row in _audit_rows(engine)] == [
        ("run_solution_addition", addition_audit["id"]),
        ("run_calibration", calibration_audit["id"]),
    ]
