"""Run the curated local acceptance profile twice against disposable resources."""

from __future__ import annotations

import os
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

from app.db.test_database import (
    TestDatabaseConfig,
    TestDatabaseSafetyError,
    own_test_database,
    reset_test_database,
    run_guarded,
    validate_test_database_environment,
    validate_test_upload_storage_path,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
FRONTEND_ROOT = REPO_ROOT / "frontend"
ACCEPTANCE_PROFILE = BACKEND_ROOT / "tests" / "acceptance-profile.json"
FRONTEND_TESTS = (
    "src/providers/__tests__/auth-provider.test.tsx",
    "src/components/__tests__/workspace-app-shell.test.tsx",
    "src/lib/api/__tests__/client.test.ts",
    "src/features/comparison/__tests__/compare-view.test.tsx",
)
ACCEPTANCE_PASSES = 2


class AcceptanceFailure(RuntimeError):
    """Raised when one acceptance phase or baseline assertion fails."""


@dataclass(frozen=True)
class DatabaseBaseline:
    """Exact disposable database row-count and sequence baseline."""

    revision: str
    table_counts: tuple[tuple[str, int], ...]
    sequence_values: tuple[tuple[str, int | None], ...]


def _run(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    phase: str,
) -> None:
    print(f"\n==> {phase}", flush=True)
    returncode = run_guarded(
        command,
        validate_test_database_environment(environment),
        cwd=cwd,
        environ=environment,
    )
    if returncode != 0:
        raise AcceptanceFailure(
            f"{phase} failed with exit code {returncode}"
        )


def _validate_backend_profile(environment: dict[str, str]) -> None:
    print("\n==> Validate backend acceptance coverage contract", flush=True)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-m",
            "acceptance",
        ],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        print(completed.stdout, end="")
        print(completed.stderr, end="", file=sys.stderr)
        raise AcceptanceFailure(
            "Backend acceptance collection failed with exit code "
            f"{completed.returncode}"
        )

    node_ids = [
        line
        for line in completed.stdout.splitlines()
        if line.startswith("tests/") and "::" in line
    ]
    profile = json.loads(ACCEPTANCE_PROFILE.read_text())
    errors = _acceptance_profile_errors(node_ids, profile)
    if errors:
        raise AcceptanceFailure(
            "Backend acceptance coverage contract failed: " + "; ".join(errors)
        )
    print(f"Validated {len(node_ids)} checked-in backend acceptance cases.")


def _acceptance_profile_errors(
    node_ids: list[str],
    profile: dict[str, object],
) -> list[str]:
    errors: list[str] = []
    if profile.get("schema_version") != 2:
        errors.append("unsupported profile schema version")
        return errors

    requirements = profile.get("requirements")
    if not isinstance(requirements, list):
        return ["requirements must be a list"]

    expected_node_ids: list[str] = []
    for requirement in requirements:
        if not isinstance(requirement, dict):
            errors.append("each requirement must be an object")
            continue
        name = requirement.get("requirement")
        requirement_node_ids = requirement.get("node_ids")
        if (
            not isinstance(name, str)
            or not isinstance(requirement_node_ids, list)
            or not requirement_node_ids
            or not all(isinstance(node_id, str) for node_id in requirement_node_ids)
        ):
            errors.append(f"invalid requirement entry {name!r}")
            continue
        expected_node_ids.extend(requirement_node_ids)

    if len(expected_node_ids) != len(set(expected_node_ids)):
        errors.append("expected node IDs must be unique")
    if len(node_ids) != len(set(node_ids)):
        errors.append("collected node IDs must be unique")

    expected = set(expected_node_ids)
    collected = set(node_ids)
    missing = sorted(expected - collected)
    unexpected = sorted(collected - expected)
    if missing:
        errors.append("missing checked-in cases: " + ", ".join(missing))
    if unexpected:
        errors.append("unexpected marked cases: " + ", ".join(unexpected))
    return errors


def _run_frontend_acceptance(bun: str, environment: dict[str, str]) -> None:
    expected = {FRONTEND_ROOT / path for path in FRONTEND_TESTS}
    missing = sorted(str(path) for path in expected if not path.is_file())
    if missing:
        raise AcceptanceFailure("Missing frontend acceptance files: " + ", ".join(missing))

    with tempfile.TemporaryDirectory(prefix="fermplot-acceptance-results-") as directory:
        report_path = Path(directory) / "frontend.json"
        _run(
            [
                bun, "run", "test:run", "--", *FRONTEND_TESTS,
                "--reporter=default", "--reporter=json", f"--outputFile={report_path}",
            ],
            cwd=FRONTEND_ROOT,
            environment=environment,
            phase="Frontend workspace-switch acceptance",
        )
        results = json.loads(report_path.read_text())["testResults"]

    collected = {Path(result["name"]) for result in results}
    errors = []
    if missing := sorted(str(path) for path in expected - collected):
        errors.append("missing checked-in files: " + ", ".join(missing))
    if unexpected := sorted(str(path) for path in collected - expected):
        errors.append("unexpected files: " + ", ".join(unexpected))
    for result in results:
        if not any(case["status"] == "passed" for case in result["assertionResults"]):
            errors.append("no executed passing cases: " + result["name"])
    if errors:
        raise AcceptanceFailure(
            "Frontend acceptance coverage contract failed: " + "; ".join(errors)
        )
    print(f"Validated {len(collected)} checked-in frontend acceptance files.")


def _migrate(config: TestDatabaseConfig, environment: dict[str, str]) -> None:
    child_environment = config.child_environment(environment)
    _run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_ROOT,
        environment=child_environment,
        phase="Migrate disposable test database",
    )
    _run(
        [sys.executable, "-m", "app.db.app_role"],
        cwd=BACKEND_ROOT,
        environment=child_environment,
        phase="Repair disposable application role",
    )
    _run(
        [sys.executable, "-m", "app.db.seeds.runner", "metrics"],
        cwd=BACKEND_ROOT,
        environment=child_environment,
        phase="Seed disposable metric catalog",
    )


def _prepare_database(
    config: TestDatabaseConfig,
    environment: dict[str, str],
) -> DatabaseBaseline:
    reset_test_database(config)
    _migrate(config, environment)
    return _database_baseline(config.migration_database_url)


def _database_baseline(database_url: str) -> DatabaseBaseline:
    engine = create_engine(database_url)
    try:
        table_names = sorted(inspect(engine).get_table_names(schema="public"))
        with engine.connect() as connection:
            revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
            if not isinstance(revision, str):
                raise AcceptanceFailure("Disposable database has no Alembic revision")

            quote = engine.dialect.identifier_preparer.quote_identifier
            table_counts = tuple(
                (
                    table_name,
                    connection.scalar(
                        text(
                            f"SELECT count(*) FROM ONLY "
                            f"{quote('public')}.{quote(table_name)}"
                        )
                    ),
                )
                for table_name in table_names
            )
            sequence_values = tuple(
                connection.execute(
                    text(
                        """
                        SELECT sequencename, last_value
                        FROM pg_sequences
                        WHERE schemaname = 'public'
                        ORDER BY sequencename
                        """
                    )
                ).tuples()
            )
        return DatabaseBaseline(
            revision=revision,
            table_counts=tuple(
                (name, int(count)) for name, count in table_counts
            ),
            sequence_values=tuple(
                (name, int(value) if value is not None else None)
                for name, value in sequence_values
            ),
        )
    finally:
        engine.dispose()


def _assert_clean_baseline(
    expected: DatabaseBaseline,
    config: TestDatabaseConfig,
    upload_path: Path,
) -> None:
    actual = _database_baseline(config.migration_database_url)
    if actual != expected:
        raise AcceptanceFailure(
            "Backend acceptance did not return the disposable database to "
            "its exact migrated baseline"
        )
    if any(upload_path.iterdir()):
        raise AcceptanceFailure(
            "Backend acceptance left files in its isolated upload directory"
        )


def _run_acceptance_pass(
    pass_number: int,
    *,
    config: TestDatabaseConfig,
    environment: dict[str, str],
    upload_path: Path,
    bun: str,
) -> None:
    print(
        f"\n######## Acceptance pass {pass_number}/{ACCEPTANCE_PASSES} ########",
        flush=True,
    )
    baseline = _prepare_database(config, environment)
    if any(upload_path.iterdir()):
        raise AcceptanceFailure("Acceptance upload directory was not initially empty")

    _run(
        [sys.executable, "-m", "pytest", "-q", "-m", "acceptance"],
        cwd=BACKEND_ROOT,
        environment=environment,
        phase="Backend workspace/persona acceptance",
    )
    _assert_clean_baseline(baseline, config, upload_path)

    _run_frontend_acceptance(bun, environment)


def main() -> int:
    """Validate resources, run two passes, and leave the disposable DB clean."""
    try:
        config = validate_test_database_environment()
        bun = shutil.which("bun")
        if bun is None:
            print("Acceptance requires Bun on PATH.", file=sys.stderr)
            return 2
        with own_test_database(config):
            return _run_owned(config, bun)
    except TestDatabaseSafetyError as exc:
        print(f"Refusing unsafe acceptance run: {exc}", file=sys.stderr)
        return 2


def _run_owned(config: TestDatabaseConfig, bun: str) -> int:
    print(
        "Acceptance uses only the validated disposable database "
        f"{config.target.database!r} and runner-owned temporary upload storage.",
        flush=True,
    )
    error: Exception | None = None
    with tempfile.TemporaryDirectory(
        prefix="fermplot-acceptance-uploads-"
    ) as temporary_uploads:
        upload_path = validate_test_upload_storage_path(temporary_uploads)
        environment = config.child_environment(os.environ)
        environment["FERMPLOT_TEST_UPLOAD_STORAGE_DIR"] = str(upload_path)
        environment["FERMPLOT_ACCEPTANCE_FAIL_ON_SKIP"] = "1"
        try:
            _validate_backend_profile(environment)
            for pass_number in range(1, ACCEPTANCE_PASSES + 1):
                _run_acceptance_pass(
                    pass_number,
                    config=config,
                    environment=environment,
                    upload_path=upload_path,
                    bun=bun,
                )
        except Exception as exc:  # noqa: BLE001 - held so cleanup runs, then reported
            error = exc
        finally:
            try:
                _prepare_database(config, environment)
                for entry in upload_path.iterdir():
                    if entry.is_dir() and not entry.is_symlink():
                        shutil.rmtree(entry)
                    else:
                        entry.unlink()
            except Exception as cleanup_error:  # noqa: BLE001 - cleanup failure is reported with the first error
                if error is None:
                    error = cleanup_error
                else:
                    print(
                        f"Acceptance cleanup also failed: {cleanup_error}",
                        file=sys.stderr,
                    )

    if error is not None:
        print(f"Acceptance failed: {error}", file=sys.stderr)
        return 1

    print(
        "\nAcceptance passed twice; disposable database and upload storage "
        "returned to baseline.",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
