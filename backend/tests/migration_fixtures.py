"""Shared migration commands, database URLs, constraint fixtures and pre-revision rows."""

import logging
import sys
import traceback
import warnings
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from subprocess import CompletedProcess
from threading import Lock
from uuid import UUID, uuid4

import pytest
from alembic.config import CommandLine, Config
from psycopg import Error as PostgresError
from sqlalchemy import Engine, create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_bytes, sha256_hex
from app.db.routing_guard import without_libpq_routing_environment
from app.db.test_database import TestDatabaseConfig, reset_test_database
from app.models.domain import (
    Acquisition,
    AcquisitionSourceSegment,
    AnalysisResult,
    AnalysisRun,
    CurationAction,
    DataSource,
    Experiment,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Run,
    RunEvent,
    Sample,
    UploadedFile,
    Workspace,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
_ALEMBIC_LOCK = Lock()


@contextmanager
def force_session_timezone(target: Engine | type[Engine], zone: str):
    """Run timestamp tests in an explicitly chosen PostgreSQL session time zone."""

    def start_in_zone(_dialect, _record, _args, parameters):
        parameters["options"] = f"{parameters.get('options', '')} -c TimeZone={zone}"

    if isinstance(target, Engine):
        target.dispose()
    event.listen(target, "do_connect", start_in_zone)
    try:
        yield
    finally:
        event.remove(target, "do_connect", start_in_zone)
        if isinstance(target, Engine):
            target.dispose()


def alembic_config(database_url: str) -> Config:
    """Return the backend's Alembic configuration bound to ``database_url``."""
    # A file name makes env.py replace pytest's root log handlers.
    config = Config()
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def _alembic(target: TestDatabaseConfig, *arguments: str) -> CompletedProcess[str]:
    """Run Alembic in this worker against a disposable database and capture its CLI result."""
    stdout, stderr = StringIO(), StringIO()
    handler = logging.StreamHandler(stderr)
    handler.setFormatter(logging.Formatter("%(levelname)-5.5s [%(name)s] %(message)s"))
    logger = logging.getLogger("alembic")
    returncode = 0
    with (
        _ALEMBIC_LOCK,
        pytest.MonkeyPatch.context() as patch,
        without_libpq_routing_environment(),
        redirect_stdout(stdout),
        redirect_stderr(stderr),
        warnings.catch_warnings(record=True) as captured_warnings,
    ):
        environment = target.child_environment()
        for name in ("DATABASE_URL", "MIGRATION_DATABASE_URL"):
            patch.setenv(name, environment[name])
        patch.setattr(sys, "path", sys.path.copy())
        level, propagate = logger.level, logger.propagate
        logger.setLevel(logging.INFO)
        logger.propagate = False
        logger.addHandler(handler)
        try:
            cli = CommandLine(prog="alembic")
            options = cli.parser.parse_args(arguments)
            if not hasattr(options, "cmd"):
                cli.parser.error("too few arguments")
            options.raiseerr = True
            config = alembic_config(environment["MIGRATION_DATABASE_URL"])
            config.cmd_opts = options
            config.stdout = config.output_buffer = stdout
            cli.run_cmd(config, options)
        except SystemExit as exc:
            if isinstance(exc.code, int):
                returncode = exc.code
            elif exc.code is not None:
                returncode = 1
                traceback.print_exc(file=stderr)
        except Exception:  # noqa: BLE001 - translate migration failures to the CLI result
            returncode = 1
            traceback.print_exc(file=stderr)
        finally:
            logger.removeHandler(handler)
            logger.setLevel(level)
            logger.propagate = propagate
            handler.close()
    stderr.writelines(
        warnings.formatwarning(item.message, item.category, item.filename, item.lineno, item.line)
        for item in captured_warnings
    )
    return CompletedProcess(arguments, returncode, stdout.getvalue(), stderr.getvalue())


def _psycopg_url(database_url: str, **changes: str) -> str:
    """Render a SQLAlchemy URL as a libpq URL, with `changes` applied to its parts."""
    return (
        make_url(database_url)
        .set(drivername="postgresql", **changes)
        .render_as_string(hide_password=False)
    )


def prepared_target(guarded_database, suffix: str, revision: str):
    """Reset a sibling database named by `suffix` and upgrade it to `revision`."""
    target = guarded_database.for_sibling_database(f"{guarded_database.target.database}_{suffix}")
    reset_test_database(target)
    previous = _alembic(target, "upgrade", revision)
    assert previous.returncode == 0, previous.stderr
    return target


DIGEST = "a" * 64


OTHER_DIGEST = "b" * 64


def _insert(connection, statement: str, **parameters) -> None:
    connection.execute(text(statement), parameters)


def insert_backfilled_plan(engine: Engine, experiment_id: UUID | str) -> None:
    """Seed a first-use revision as stored before control history was recorded."""
    document = canonical_bytes({"schema_version": 1}, ARTIFACT_V1)
    with engine.begin() as connection:
        _insert(
            connection,
            """
            INSERT INTO experiment_analysis_plan_revisions (
                workspace_id, experiment_id, revision, document, document_digest,
                convention_version_id, cause, first_use_operation, after_results,
                results_evidence, correction
            )
            SELECT e.workspace_id, e.id, 1, CAST(:document AS jsonb), :digest,
                   v.id, 'first_use', 'backfill', false, '{}'::jsonb, false
            FROM experiments e CROSS JOIN analysis_convention_versions v
            WHERE e.id = :experiment AND v.version = 1
            """,
            experiment=experiment_id,
            document=document.decode(),
            digest=sha256_hex(document),
        )


def _seed_workspace_graph(engine: Engine) -> dict[str, UUID]:
    owners = (
        "workspace",
        "experiment",
        "run",
        "file",
        "source",
        "job",
        "mapping",
        "acquisition",
        "segment",
        "channel",
        "analysis",
        "result",
        "event",
        "sample",
        "curation",
    )
    ids = {f"{owner}_{suffix}": uuid4() for owner in owners for suffix in ("a", "b")}
    ids.update({f"{owner}_a2": uuid4() for owner in ("run", "source", "analysis", "result")})
    with Session(engine) as db:
        ids["measurement_type"] = db.scalar(
            select(MeasurementType.id).order_by(MeasurementType.code).limit(1)
        )
        ids["metric_a"] = ids["measurement_type"]
        metric = ids["measurement_type"]
        for suffix in ("a", "b"):
            workspace, run, source = (
                ids[f"{owner}_{suffix}"] for owner in ("workspace", "run", "source")
            )
            db.add(
                Workspace(
                    id=workspace, slug=f"workspace-{suffix}", name=f"Workspace {suffix.upper()}"
                )
            )
            db.flush()
            db.add(
                Experiment(
                    id=ids[f"experiment_{suffix}"],
                    workspace_id=workspace,
                    name=f"Experiment {suffix.upper()}",
                )
            )
            db.add(
                UploadedFile(
                    id=ids[f"file_{suffix}"],
                    workspace_id=workspace,
                    filename=f"{suffix}.csv",
                    file_size=1,
                )
            )
            db.flush()
            db.add(
                Run(
                    id=run,
                    workspace_id=workspace,
                    experiment_id=ids[f"experiment_{suffix}"],
                    name=f"Run {suffix.upper()}",
                )
            )
            db.flush()
            data_source = DataSource(
                id=source,
                workspace_id=workspace,
                run_id=run,
                uploaded_file_id=ids[f"file_{suffix}"],
                source_type="csv_upload",
                source_name=f"source-{suffix}",
            )
            db.add(data_source)
            db.add(
                AnalysisRun(
                    id=ids[f"analysis_{suffix}"],
                    workspace_id=workspace,
                    run_id=run,
                    analysis_type="growth",
                    method_version="v1",
                )
            )
            db.add(RunEvent(id=ids[f"event_{suffix}"], run_id=run, event_type="sample"))
            db.add(
                CurationAction(
                    id=ids[f"curation_{suffix}"],
                    workspace_id=workspace,
                    action_type="mark_invalid",
                    actor="test",
                )
            )
            db.flush()
            db.add(IngestionJob(id=ids[f"job_{suffix}"], data_source_id=source))
            db.add(
                MetricMapping(
                    id=ids[f"mapping_{suffix}"],
                    data_source_id=source,
                    column_name=f"value-{suffix}",
                    measurement_type_id=metric,
                    resolution_method="exact",
                )
            )
            db.add(
                Acquisition(
                    id=ids[f"acquisition_{suffix}"],
                    workspace_id=workspace,
                    run_id=run,
                    source_kind="timeseries",
                    identity_status="recorded",
                    native_origin={
                        "schema_version": 1,
                        "kind": "source_relative",
                        "data_source_id": str(source),
                    },
                )
            )
            db.add(
                AnalysisResult(
                    id=ids[f"result_{suffix}"],
                    analysis_run_id=ids[f"analysis_{suffix}"],
                    result_type="scalar",
                    measurement_type_id=metric,
                )
            )
            db.add(
                Sample(
                    id=ids[f"sample_{suffix}"],
                    run_id=run,
                    data_source_id=source,
                    sample_code=f"sample-{suffix}",
                    run_event_id=ids[f"event_{suffix}"],
                )
            )
            db.flush()
            db.add(
                AcquisitionSourceSegment(
                    id=ids[f"segment_{suffix}"],
                    workspace_id=workspace,
                    run_id=run,
                    acquisition_id=ids[f"acquisition_{suffix}"],
                    data_source_id=source,
                    channel_key=f"value-{suffix}",
                    channel_kind="parser_column",
                    mapping_policy="new_channel",
                    segment_metadata={
                        "schema_version": 1,
                        "kind": "whole_channel",
                        "coordinate_frame": "source_relative",
                        "parser_version": data_source.parser_version,
                        "timestamp_policy": data_source.timestamp_policy,
                        "interpretation_timezone": data_source.interpretation_timezone,
                    },
                )
            )
            db.flush()
            db.add(
                MeasurementChannel(
                    id=ids[f"channel_{suffix}"],
                    workspace_id=workspace,
                    run_id=run,
                    data_source_id=source,
                    ingestion_job_id=ids[f"job_{suffix}"],
                    acquisition_id=ids[f"acquisition_{suffix}"],
                    acquisition_source_segment_id=ids[f"segment_{suffix}"],
                    measurement_type_id=metric,
                    metric_mapping_id=ids[f"mapping_{suffix}"],
                    column_name=f"value-{suffix}",
                    variable_name="od_600",
                    variable_display_name=f"value-{suffix}",
                    unit_resolution="absent",
                    time_source="export",
                    point_count=1,
                    first_time_hours=0.0,
                    last_time_hours=0.0,
                    min_value=1.0,
                    max_value=1.0,
                    last_value=1.0,
                    row_index=[0],
                    time_hours=[0.0],
                    value=[1.0],
                )
            )
        db.add(
            Run(
                id=ids["run_a2"],
                workspace_id=ids["workspace_a"],
                experiment_id=ids["experiment_a"],
                name="Run A2",
            )
        )
        db.flush()
        db.add(
            DataSource(
                id=ids["source_a2"],
                workspace_id=ids["workspace_a"],
                run_id=ids["run_a2"],
                source_type="api_import",
                source_name="source-a2",
            )
        )
        db.add(
            AnalysisRun(
                id=ids["analysis_a2"],
                workspace_id=ids["workspace_a"],
                run_id=ids["run_a2"],
                analysis_type="growth",
                method_version="v1",
            )
        )
        db.flush()
        db.add(
            AnalysisResult(
                id=ids["result_a2"],
                analysis_run_id=ids["analysis_a2"],
                result_type="scalar",
                measurement_type_id=metric,
            )
        )
        db.commit()
    return ids


def postgres_error(error: DBAPIError) -> PostgresError:
    assert isinstance(error.orig, PostgresError)
    return error.orig


def _refused(engine, statement, parameters=None):
    """Run one statement in its own transaction and return the SQLSTATE it was refused with."""
    with pytest.raises(IntegrityError) as error:
        with engine.begin() as connection:
            connection.execute(text(statement), parameters or {})
    cause = postgres_error(error.value)
    return cause.sqlstate, cause.diag.constraint_name


@pytest.fixture
def migrated_engine(guarded_database):
    """Open an owner engine on the integration fixture's existing per-test head clone."""
    engine = create_engine(guarded_database.migration_database_url)
    try:
        yield engine
    finally:
        engine.dispose()


def _refusal(engine, statement: str, parameters: dict[str, object]) -> tuple[str, str]:
    with pytest.raises(IntegrityError) as error:
        with engine.begin() as connection:
            connection.execute(text(statement), parameters)
    cause = postgres_error(error.value)
    state, message = cause.sqlstate, cause.diag.message_primary
    assert state is not None and message is not None
    return state, message
