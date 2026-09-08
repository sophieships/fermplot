"""Revision run_origin_20260903_01 preserves coherent runs and repairs the rest."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from app.db.test_database import reset_test_database

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "curation_ident_20260903_01"
ORIGIN_REVISION = "run_origin_20260903_01"


def _alembic(target, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=target.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )


def _insert_measurement_chain(
    connection,
    *,
    workspace_id,
    run_id,
    metric_id,
    time_hours: float,
    timestamp: str | None,
    source_id=None,
):
    """Insert one raw, normalized and curated row; pass ``source_id`` to extend a source."""
    job_id = uuid4()
    raw_id = uuid4()
    normalized_id = uuid4()
    if source_id is None:
        source_id = uuid4()
        connection.execute(
            text(
                """
                INSERT INTO data_sources
                    (id, workspace_id, run_id, source_type, source_name)
                VALUES (:source_id, :workspace_id, :run_id, 'csv_upload', 'origin migration')
                """
            ),
            {"source_id": source_id, "workspace_id": workspace_id, "run_id": run_id},
        )
    connection.execute(
        text(
            """
            INSERT INTO ingestion_jobs (id, data_source_id, status, step_details)
            VALUES (:job_id, :source_id, 'completed', CAST(:details AS jsonb))
            """
        ),
        {
            "job_id": job_id,
            "source_id": source_id,
            "details": json.dumps({"workspace_id": str(workspace_id)}),
        },
    )
    shared = {
        "raw_id": raw_id,
        "normalized_id": normalized_id,
        "job_id": job_id,
        "source_id": source_id,
        "workspace_id": workspace_id,
        "run_id": run_id,
        "metric_id": metric_id,
        "time_hours": time_hours,
        "timestamp": timestamp,
    }
    connection.execute(
        text(
            """
            INSERT INTO measurements_raw
                (id, job_id, data_source_id, row_index, column_name,
                 time_hours, ts_utc, value_raw, value_numeric)
            VALUES
                (:raw_id, :job_id, :source_id, 0, 'OD 600',
                 :time_hours, :timestamp, '0.1', 0.1)
            """
        ),
        shared,
    )
    connection.execute(
        text(
            """
            INSERT INTO measurements_normalized
                (id, raw_measurement_id, job_id, data_source_id,
                 measurement_type_id, time_hours, ts_utc, value_numeric)
            VALUES
                (:normalized_id, :raw_id, :job_id, :source_id,
                 :metric_id, :time_hours, :timestamp, 0.1)
            """
        ),
        shared,
    )
    connection.execute(
        text(
            """
            INSERT INTO measurements
                (workspace_id, run_id, measurement_type_id, time_hours, ts_utc,
                 value_numeric, normalized_measurement_id, ingestion_job_id)
            VALUES
                (:workspace_id, :run_id, :metric_id, :time_hours, :timestamp,
                 0.1, :normalized_id, :job_id)
            """
        ),
        shared,
    )
    return source_id


def _layer_times(connection, run_id) -> tuple[float, float, float]:
    return connection.execute(
        text(
            """
            SELECT raw.time_hours, normalized.time_hours, curated.time_hours
            FROM measurements AS curated
            JOIN measurements_normalized AS normalized
              ON normalized.id = curated.normalized_measurement_id
            JOIN measurements_raw AS raw
              ON raw.id = normalized.raw_measurement_id
            WHERE curated.run_id = :run_id
            """
        ),
        {"run_id": run_id},
    ).one()


@pytest.mark.integration
def test_run_origin_migration_passes_shifts_and_clears_set_based(guarded_database):
    target = guarded_database.for_sibling_database(f"{guarded_database.target.database}_run_origin")
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        previous = _alembic(target, "upgrade", PREVIOUS_REVISION)
        assert previous.returncode == 0, previous.stderr
        with engine.begin() as connection:
            workspace_id = connection.execute(
                text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
            ).scalar_one()
            metric_id = connection.execute(
                text(
                    """
                    INSERT INTO measurement_types (code, name)
                    VALUES ('run-origin-test', 'Run origin test')
                    RETURNING id
                    """
                )
            ).scalar_one()
            run_ids = {
                name: uuid4()
                for name in (
                    "passed",
                    "shifted",
                    "cleared",
                    "uninitialized",
                    "corpus",
                    "split_frame",
                )
            }
            connection.execute(
                text(
                    """
                    INSERT INTO runs
                        (id, workspace_id, name, run_start_ts_utc, run_end_ts_utc)
                    VALUES
                        (:passed, :workspace_id, 'passed',
                         '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z'),
                        (:shifted, :workspace_id, 'shifted',
                         '2025-01-01T00:00:00Z', '2025-01-05T00:00:00Z'),
                        (:cleared, :workspace_id, 'cleared',
                         '2025-01-03T00:00:00Z', '2025-01-03T05:00:00Z'),
                        (:uninitialized, :workspace_id, 'uninitialized', NULL, NULL),
                        (:corpus, :workspace_id, 'corpus', NULL, NULL),
                        (:split_frame, :workspace_id, 'split_frame',
                         '2025-04-01T00:00:00Z', '2025-04-02T01:00:00Z')
                    """
                ),
                {**run_ids, "workspace_id": workspace_id},
            )
            _insert_measurement_chain(
                connection,
                workspace_id=workspace_id,
                run_id=run_ids["passed"],
                metric_id=metric_id,
                time_hours=0,
                timestamp="2025-01-01T00:00:00Z",
            )
            _insert_measurement_chain(
                connection,
                workspace_id=workspace_id,
                run_id=run_ids["shifted"],
                metric_id=metric_id,
                time_hours=0,
                timestamp="2025-01-02T00:00:00Z",
            )
            relative_source = _insert_measurement_chain(
                connection,
                workspace_id=workspace_id,
                run_id=run_ids["cleared"],
                metric_id=metric_id,
                time_hours=5,
                timestamp=None,
            )
            _insert_measurement_chain(
                connection,
                workspace_id=workspace_id,
                run_id=run_ids["uninitialized"],
                metric_id=metric_id,
                time_hours=3,
                timestamp="2025-02-01T00:00:00Z",
            )
            # The shape a repaired corpus run has: relative source layers, and
            # absolute times only on the curated rows a previous repair stamped.
            corpus_source = _insert_measurement_chain(
                connection,
                workspace_id=workspace_id,
                run_id=run_ids["corpus"],
                metric_id=metric_id,
                time_hours=2,
                timestamp=None,
            )
            connection.execute(
                text(
                    "UPDATE measurements SET ts_utc = '2025-03-01T02:00:00Z' "
                    "WHERE run_id = :run_id"
                ),
                {"run_id": run_ids["corpus"]},
            )
            # Two files, each parsed against its own base: the run agrees with the
            # origin at its earliest row and is 24 h out on every row of the second.
            for day in (1, 2):
                file_source = None
                for file_hours in (0.0, 1.0):
                    file_source = _insert_measurement_chain(
                        connection,
                        workspace_id=workspace_id,
                        run_id=run_ids["split_frame"],
                        metric_id=metric_id,
                        time_hours=file_hours,
                        timestamp=f"2025-04-0{day}T0{int(file_hours)}:00:00Z",
                        source_id=file_source,
                    )
            connection.execute(
                text(
                    """
                    INSERT INTO process_phases
                        (run_id, phase_type, start_ts_utc, end_ts_utc,
                         start_time_hours, end_time_hours)
                    VALUES (:run_id, 'production',
                            '2025-01-02T00:00:00Z', '2025-01-03T00:00:00Z', 0, 24),
                           (:run_id, 'batch',
                            '2025-01-02T00:00:00Z', NULL, 0, 6)
                    """
                ),
                {"run_id": run_ids["shifted"]},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO samples (run_id, sample_code, sample_ts_utc, sample_time_hours)
                    VALUES (:run_id, 'S1', '2025-01-02T06:00:00Z', 6)
                    """
                ),
                {"run_id": run_ids["shifted"]},
            )

        head = _alembic(target, "upgrade", ORIGIN_REVISION)
        assert head.returncode == 0, head.stderr
        assert "3 passed / 2 shifted / 1 cleared" in head.stderr
        with engine.connect() as connection:
            rows = {
                row.name: row
                for row in connection.execute(
                    text(
                        """
                        SELECT name, origin_ts_utc, origin_kind, run_start_ts_utc,
                               run_end_ts_utc, data_revision
                        FROM runs
                        WHERE id IN (:passed, :shifted, :cleared, :uninitialized,
                                     :corpus, :split_frame)
                        """
                    ),
                    run_ids,
                ).all()
            }
            assert {name: row.origin_kind for name, row in rows.items()} == {
                "cleared": None,
                "passed": "derived",
                "shifted": "derived",
                "uninitialized": "derived",
                "corpus": "declared",
                "split_frame": "derived",
            }
            assert tuple(rows["cleared"])[1:5] == (None, None, None, None)
            assert tuple(_layer_times(connection, run_ids["passed"])) == (0, 0, 0)
            assert tuple(_layer_times(connection, run_ids["shifted"])) == (24, 24, 24)
            assert tuple(_layer_times(connection, run_ids["cleared"])) == (5, 5, 5)
            assert tuple(_layer_times(connection, run_ids["uninitialized"])) == (3, 3, 3)
            # (b) a run with timestamp rows and no start is initialized from them.
            assert rows["uninitialized"].origin_ts_utc.isoformat() == (
                "2025-01-31T21:00:00+00:00"
            )
            assert (
                rows["uninitialized"].run_start_ts_utc
                == rows["uninitialized"].origin_ts_utc
            )
            # (a) the end boundary is restated as the latest absolute measurement.
            assert rows["shifted"].run_end_ts_utc.isoformat() == "2025-01-02T00:00:00+00:00"
            # (d) every run the revision changed is a new scientific state.
            assert {name: row.data_revision for name, row in rows.items()} == {
                "passed": 1,
                "shifted": 1,
                "cleared": 1,
                "uninitialized": 1,
                "corpus": 1,
                "split_frame": 1,
            }
            # HIGH-1: the second file's rows are restated, not left in their own frame.
            assert connection.execute(
                text(
                    """
                    SELECT raw.time_hours, normalized.time_hours, curated.time_hours
                    FROM measurements AS curated
                    JOIN measurements_normalized AS normalized
                      ON normalized.id = curated.normalized_measurement_id
                    JOIN measurements_raw AS raw
                      ON raw.id = normalized.raw_measurement_id
                    WHERE curated.run_id = :run_id
                    ORDER BY curated.ts_utc
                    """
                ),
                {"run_id": run_ids["split_frame"]},
            ).all() == [(0, 0, 0), (1, 1, 1), (24, 24, 24), (25, 25, 25)]
            phases = {
                row.phase_type: (row.start_time_hours, row.end_time_hours)
                for row in connection.execute(
                    text(
                        """
                        SELECT phase_type, start_time_hours, end_time_hours
                        FROM process_phases WHERE run_id = :run_id
                        """
                    ),
                    {"run_id": run_ids["shifted"]},
                ).all()
            }
            assert phases["production"] == (24, 48)
            # HIGH-2: the bound with no timestamp moves with its partner, so the
            # phase never lands with its two relative bounds in different frames.
            assert phases["batch"] == (24, 30)
            assert (
                connection.execute(
                    text("SELECT sample_time_hours FROM samples WHERE run_id = :run_id"),
                    {"run_id": run_ids["shifted"]},
                ).scalar_one()
                == 30
            )
            assert (
                connection.execute(
                    text("SELECT origin_provenance FROM data_sources WHERE id = :source_id"),
                    {"source_id": relative_source},
                ).scalar_one()
                == "relative_frame"
            )
            # A declared origin projects its relative-frame source layers, so the
            # migrated state satisfies the contract without a later repair pass.
            assert connection.execute(
                text(
                    """
                    SELECT raw.ts_utc, normalized.ts_utc, normalized.time_source
                    FROM measurements_raw AS raw
                    JOIN measurements_normalized AS normalized
                      ON normalized.raw_measurement_id = raw.id
                    WHERE raw.data_source_id = :source_id
                    """
                ),
                {"source_id": corpus_source},
            ).one() == (
                datetime(2025, 3, 1, 2, tzinfo=timezone.utc),
                datetime(2025, 3, 1, 2, tzinfo=timezone.utc),
                "projected",
            )

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            columns = set(
                connection.execute(
                    text(
                        """
                        SELECT table_name || '.' || column_name
                        FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND ((table_name = 'runs' AND column_name LIKE 'origin%')
                            OR (table_name = 'data_sources'
                                AND column_name = 'origin_provenance'))
                        """
                    )
                ).scalars()
            )
            assert columns == set()

        refusal = _alembic(target, "downgrade", "base")
        assert refusal.returncode != 0
        assert "frozen baseline cannot be downgraded" in refusal.stderr
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.scale
def test_run_origin_migration_keeps_the_repaired_corpus_coherent(guarded_database):
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_run_origin_scale"
    )
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        previous = _alembic(target, "upgrade", PREVIOUS_REVISION)
        assert previous.returncode == 0, previous.stderr
        with engine.begin() as connection:
            workspace_id = connection.execute(
                text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
            ).scalar_one()
            metric_id = connection.execute(
                text(
                    """
                    INSERT INTO measurement_types (code, name)
                    VALUES ('run-origin-scale', 'Run origin scale')
                    RETURNING id
                    """
                )
            ).scalar_one()
            connection.execute(
                text(
                    """
                    WITH inserted_runs AS (
                        INSERT INTO runs
                            (workspace_id, name, run_start_ts_utc, run_end_ts_utc)
                        SELECT :workspace_id,
                               'run-origin-scale-' || run_number,
                               '2025-01-01T00:00:00Z'::timestamptz,
                               '2025-01-03T03:00:00Z'::timestamptz
                        FROM generate_series(1, 1010) AS run_number
                        RETURNING id, workspace_id
                    )
                    INSERT INTO measurements
                        (workspace_id, run_id, measurement_type_id,
                         time_hours, ts_utc, value_numeric)
                    SELECT inserted_runs.workspace_id,
                           inserted_runs.id,
                           :metric_id,
                           elapsed_hour,
                           '2025-01-01T00:00:00Z'::timestamptz
                               + elapsed_hour * INTERVAL '1 hour',
                           elapsed_hour
                    FROM inserted_runs
                    CROSS JOIN generate_series(0, 51) AS elapsed_hour
                    """
                ),
                {"workspace_id": workspace_id, "metric_id": metric_id},
            )
            # A second file per run, parsed against its own base a day later:
            # every one of these rows has to be restated from its timestamp.
            connection.execute(
                text(
                    """
                    INSERT INTO measurements
                        (workspace_id, run_id, measurement_type_id,
                         time_hours, ts_utc, value_numeric)
                    SELECT run_row.workspace_id,
                           run_row.id,
                           :metric_id,
                           elapsed_hour,
                           '2025-01-02T00:00:00Z'::timestamptz
                               + elapsed_hour * INTERVAL '1 hour',
                           elapsed_hour
                    FROM runs AS run_row
                    CROSS JOIN generate_series(0, 51) AS elapsed_hour
                    WHERE run_row.name LIKE 'run-origin-scale-%'
                    """
                ),
                {"metric_id": metric_id},
            )

        head = _alembic(target, "upgrade", ORIGIN_REVISION)
        print(head.stderr.strip())
        assert head.returncode == 0, head.stderr
        assert "0 passed / 1010 shifted / 0 cleared" in head.stderr
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text(
                        """
                    SELECT count(*)
                    FROM measurements AS measurement
                    JOIN runs AS run_row ON run_row.id = measurement.run_id
                    WHERE abs(
                        measurement.time_hours
                        - EXTRACT(EPOCH FROM (measurement.ts_utc - run_row.origin_ts_utc))
                            / 3600.0
                    ) > 1e-9
                    """
                    )
                ).scalar_one()
                == 0
            )
            # The second file's rows read 24..75, not the 0..51 it was parsed with.
            assert connection.execute(
                text(
                    """
                    SELECT min(time_hours), max(time_hours)
                    FROM measurements AS measurement
                    JOIN runs AS run_row ON run_row.id = measurement.run_id
                    WHERE run_row.name = 'run-origin-scale-1'
                    """
                )
            ).one() == (0, 75)
    finally:
        engine.dispose()


@pytest.mark.integration
def test_sample_hours_migration_only_repairs_missing_known_coordinates(guarded_database):
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_sample_hours"
    )
    reset_test_database(target)
    previous = _alembic(target, "upgrade", "screening_imports_20260906_01")
    assert previous.returncode == 0, previous.stderr
    engine = create_engine(target.migration_database_url)
    runs = [uuid4(), uuid4(), uuid4()]
    workspace = "00000000-0000-4000-8000-000000000099"
    try:
        with engine.begin() as connection:
            for index, run_id in enumerate(runs):
                connection.execute(text(
                    "INSERT INTO runs (id, workspace_id, name, origin_ts_utc, origin_kind, data_revision) "
                    "VALUES (:id, :workspace, 'sample migration', :origin, :kind, 10)"
                ), {"id": run_id, "workspace": workspace,
                    "origin": None if index == 2 else datetime(2025, 1, 1, tzinfo=timezone.utc),
                    "kind": None if index == 2 else "declared"})
            for run_index, code, hours, timestamp in [
                (0, "repair-one", None, "2025-01-01T02:00:00Z"),
                (0, "repair-two", None, "2024-12-31T23:00:00Z"),
                (0, "explicit", 9.0, "2025-01-01T02:00:00Z"),
                (0, "relative", 4.0, None),
                (1, "untimed", None, None),
                (2, "no-origin", None, "2025-01-01T02:00:00Z"),
            ]:
                connection.execute(text(
                    "INSERT INTO samples (run_id, sample_code, sample_time_hours, sample_ts_utc) "
                    "VALUES (:run, :code, :hours, :timestamp)"
                ), {"run": runs[run_index], "code": code, "hours": hours, "timestamp": timestamp})
            before = connection.execute(text(
                "SELECT id, run_id, sample_code, sample_ts_utc FROM samples ORDER BY id"
            )).all()
        upgrade = _alembic(target, "upgrade", "sample_hours_20260908_01")
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert dict(connection.execute(text(
                "SELECT sample_code, sample_time_hours FROM samples"
            )).all()) == {
                "repair-one": 2.0, "repair-two": -1.0, "explicit": 9.0,
                "relative": 4.0, "untimed": None, "no-origin": None,
            }
            assert dict(connection.execute(text("SELECT id, data_revision FROM runs")).all()) == {
                runs[0]: 11, runs[1]: 10, runs[2]: 10,
            }
            assert connection.execute(text(
                "SELECT id, run_id, sample_code, sample_ts_utc FROM samples ORDER BY id"
            )).all() == before
    finally:
        engine.dispose()
