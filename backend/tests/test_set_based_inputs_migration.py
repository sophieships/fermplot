"""Revision set_based_inputs_20261014_01: input ids are checked in one statement."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, insert, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementType, UploadedFile, Workspace
from tests.migration_fixtures import _alembic, prepared_target

PREVIOUS_REVISION = "admin_audit_targets_20261011_01"
SET_BASED_REVISION = "set_based_inputs_20261014_01"

_INSERT_ANALYSIS = """
    INSERT INTO analysis_runs (
        id, workspace_id, run_id, uploaded_file_id, analysis_type, method_version,
        input_measurement_ids
    )
    VALUES (
        :id, :workspace_id, :run_id, :file_id, 'growth', 'v1',
        CAST(:inputs AS jsonb)
    )
"""

_INSERT_DERIVED = """
    INSERT INTO derived_metrics (
        id, run_id, analysis_run_id, result_type, method_version, version,
        lineage_hash, input_measurement_ids
    )
    VALUES (
        :id, :run_id, :analysis_id, :lineage_hash, 'v1', 1, :lineage_hash,
        CAST(:inputs AS jsonb)
    )
"""


def _seed(engine) -> dict[str, object]:
    ids = {
        name: uuid4()
        for name in (
            "workspace_a",
            "workspace_b",
            "run_a",
            "run_a2",
            "run_b",
            "file_a",
            "file_a2",
            "file_b",
            "first",
            "second",
            "other_run",
            "other_file",
            "other_workspace",
        )
    }
    with Session(engine) as db:
        metric = uuid4()
        db.execute(insert(MeasurementType).values(id=metric, code="set-inputs-probe", name="Probe"))
        for suffix in ("a", "b"):
            db.add(
                Workspace(
                    id=ids[f"workspace_{suffix}"],
                    slug=f"inputs-{suffix}",
                    name=f"Inputs {suffix.upper()}",
                )
            )
        db.flush()
        for run, workspace in (
            ("run_a", "workspace_a"),
            ("run_a2", "workspace_a"),
            ("run_b", "workspace_b"),
        ):
            db.execute(
                text(
                    "INSERT INTO runs (id, workspace_id, name) VALUES (:id, :workspace_id, :name)"
                ),
                {"id": ids[run], "workspace_id": ids[workspace], "name": run},
            )
        for file, workspace in (
            ("file_a", "workspace_a"),
            ("file_a2", "workspace_a"),
            ("file_b", "workspace_b"),
        ):
            db.add(
                UploadedFile(
                    id=ids[file], workspace_id=ids[workspace], filename=f"{file}.csv", file_size=1
                )
            )
        db.flush()
        for measurement, workspace, run, file in (
            ("first", "workspace_a", "run_a", "file_a"),
            ("second", "workspace_a", "run_a", "file_a"),
            ("other_run", "workspace_a", "run_a2", "file_a"),
            ("other_file", "workspace_a", "run_a", "file_a2"),
            ("other_workspace", "workspace_b", "run_b", "file_b"),
        ):
            db.execute(
                insert(Measurement).values(
                    id=ids[measurement],
                    workspace_id=ids[workspace],
                    run_id=ids[run],
                    file_id=ids[file],
                    measurement_type_id=metric,
                    time_hours=0,
                    value_numeric=1,
                )
            )
        db.commit()
    return ids


def _inputs(*values) -> str:
    return json.dumps([str(value) if value is not None else None for value in values])


def _analysis(ids, inputs: str, *, run="run_a", file="file_a") -> dict[str, object]:
    return {
        "id": uuid4(),
        "workspace_id": ids["workspace_a"],
        "run_id": ids[run] if run else None,
        "file_id": ids[file] if file else None,
        "inputs": inputs,
    }


def _refusal(engine, statement: str, parameters: dict[str, object]) -> tuple[str, str]:
    with pytest.raises(IntegrityError) as error:
        with engine.begin() as connection:
            connection.execute(text(statement), parameters)
    return error.value.orig.sqlstate, error.value.orig.diag.message_primary


def _blocked(engine, statement: str, parameters: dict[str, object]) -> bool:
    """Run and roll back `statement` under a short lock timeout; True when it had to wait."""
    with engine.connect() as connection:
        connection.begin()
        connection.execute(text("SET LOCAL lock_timeout = '250ms'"))
        try:
            connection.execute(text(statement), parameters)
        except DBAPIError as error:
            if error.orig.sqlstate != "55P03":
                raise
            return True
        finally:
            connection.rollback()
    return False


_CURATE = "UPDATE measurements SET quality = 'suspect' WHERE id = :id"
_DELETE = "DELETE FROM measurements WHERE id = :id"


@pytest.mark.integration
def test_set_based_checks_keep_every_refusal_and_let_input_rows_be_updated(guarded_database):
    target = prepared_target(guarded_database, "set_inputs", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        ids = _seed(engine)
        head = _alembic(target, "upgrade", SET_BASED_REVISION)
        assert head.returncode == 0, head.stderr

        crosses = (
            "23514",
            "analysis input measurement crosses input or workspace",
        )
        for inputs, expected in (
            (_inputs(ids["other_workspace"]), crosses),
            (_inputs(ids["first"], uuid4()), crosses),
            (_inputs(ids["first"], None), crosses),
            (_inputs(ids["first"], ids["other_run"]), crosses),
            (_inputs(ids["first"], ids["other_file"]), crosses),
            (
                json.dumps([str(ids["first"]), "not-a-uuid"]),
                ("23514", "analysis input measurement is not a UUID"),
            ),
            (
                json.dumps({"id": str(ids["first"])}),
                ("23514", "analysis input_measurement_ids must be an array"),
            ),
        ):
            assert _refusal(engine, _INSERT_ANALYSIS, _analysis(ids, inputs)) == expected

        # A file-scoped analysis run is checked against its file and workspace only.
        file_scoped = _analysis(ids, _inputs(ids["first"], ids["other_run"]), run=None)
        with engine.begin() as connection:
            connection.execute(text(_INSERT_ANALYSIS), file_scoped)

        derived_crosses = ("23514", "derived metric input crosses run or workspace")
        for inputs in (
            _inputs(ids["other_run"]),
            _inputs(ids["other_workspace"]),
            _inputs(ids["first"], None),
            _inputs(uuid4()),
        ):
            assert (
                _refusal(
                    engine,
                    _INSERT_DERIVED,
                    {
                        "id": uuid4(),
                        "run_id": ids["run_a"],
                        "analysis_id": None,
                        "lineage_hash": "standalone",
                        "inputs": inputs,
                    },
                )
                == derived_crosses
            )

        valid_inputs = _inputs(ids["first"], ids["second"], ids["first"])
        analysis = _analysis(ids, valid_inputs)
        with engine.connect() as recomputing:
            recomputing.begin()
            recomputing.execute(text(_INSERT_ANALYSIS), analysis)
            recomputing.execute(
                text(_INSERT_DERIVED),
                {
                    "id": uuid4(),
                    "run_id": ids["run_a"],
                    "analysis_id": analysis["id"],
                    "lineage_hash": "derived",
                    "inputs": valid_inputs,
                },
            )
            assert not _blocked(engine, _CURATE, {"id": ids["first"]})
            assert _blocked(engine, _DELETE, {"id": ids["second"]})
            recomputing.commit()

        assert _refusal(
            engine,
            _INSERT_DERIVED,
            {
                "id": uuid4(),
                "run_id": ids["run_a"],
                "analysis_id": analysis["id"],
                "lineage_hash": "disagrees",
                "inputs": _inputs(ids["first"]),
            },
        ) == ("23514", "derived metric inputs disagree with analysis run")

        with engine.begin() as connection:
            connection.execute(text(_DELETE), {"id": ids["second"]})
        assert (
            _refusal(
                engine,
                _INSERT_DERIVED,
                {
                    "id": uuid4(),
                    "run_id": ids["run_a"],
                    "analysis_id": analysis["id"],
                    "lineage_hash": "deleted-input",
                    "inputs": valid_inputs,
                },
            )
            == derived_crosses
        )

        with engine.connect() as connection:
            stored = connection.execute(
                text("SELECT count(*) FROM derived_metrics WHERE analysis_run_id = :id"),
                {"id": analysis["id"]},
            ).scalar_one()
        assert stored == 1

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as recomputing:
            recomputing.begin()
            recomputing.execute(text(_INSERT_ANALYSIS), _analysis(ids, _inputs(ids["first"])))
            assert _blocked(engine, _CURATE, {"id": ids["first"]})
            recomputing.rollback()
        assert (
            _refusal(engine, _INSERT_ANALYSIS, _analysis(ids, _inputs(ids["other_workspace"])))
            == crosses
        )
    finally:
        engine.dispose()
