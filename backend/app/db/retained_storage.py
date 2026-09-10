"""Measure the retained volume, or apply one reviewed capacity floor and workspace allowance."""

import argparse
import json
import os
import tempfile
from pathlib import Path
from time import monotonic
from uuid import UUID

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.transaction_budget import transaction_budget
from app.schemas.retained_storage_configuration import RetainedStoragePlan
from app.services.retained_storage import retained_file_exclusion
from app.services.retained_storage_operations import (
    apply_plan,
    checkpoint,
    document_digest,
    measure,
    plan_template,
)

DOCUMENT_BYTE_LIMIT = 1024 * 1024
MEASUREMENT_SECONDS = 60


def _read(path: Path) -> str:
    with path.open("rb") as handle:
        payload = handle.read(DOCUMENT_BYTE_LIMIT + 1)
    if len(payload) > DOCUMENT_BYTE_LIMIT:
        raise ValueError("Plan document exceeds 1 MiB")
    return payload.decode("utf-8")


def _write(path: Path, payload: str) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
        handle.write(payload)


def write_measurement(
    db: Session, *, workspace_id: UUID, storage_root: Path, output: Path, deadline: float
) -> dict:
    """Publish a private measurement directory only after the whole observation succeeds."""
    if output.exists():
        raise ValueError("Measurement output already exists; choose a new directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    measurement = measure(
        db, workspace_id=workspace_id, storage_root=storage_root, deadline=deadline
    )
    digest = document_digest(measurement)
    with tempfile.TemporaryDirectory(prefix=".retained-storage-", dir=output.parent) as staging:
        _write(Path(staging) / "measurement.json", measurement.model_dump_json(indent=2))
        _write(
            Path(staging) / "plan-template.json",
            json.dumps(plan_template(measurement), indent=2, sort_keys=True),
        )
        checkpoint(deadline, "retained_measurement_deadline")
        os.rename(staging, output)
    return {
        "schema_version": 1,
        "workspace_id": str(workspace_id),
        "measurement_digest": digest,
        "root": measurement.volume.root,
        "device": measurement.volume.device,
        "available_bytes": measurement.volume.available_bytes,
        "capacity_configured": measurement.capacity is not None,
        "budget_configured": measurement.budget is not None,
        "output": str(output),
    }


def main() -> int:
    """Require explicit database, root, workspace, review digest and attribution to apply."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=UUID, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Read-only measurement (default)")
    mode.add_argument("--apply", type=Path, help="One reviewed plan document")
    parser.add_argument("--output", type=Path, help="New private directory for the measurement")
    parser.add_argument("--expected-digest")
    parser.add_argument("--actor")
    parser.add_argument("--reason")
    args = parser.parse_args()
    database_url = os.environ.get("MIGRATION_DATABASE_URL")
    if not database_url:
        parser.error("MIGRATION_DATABASE_URL is required")
    storage_root = os.environ.get("UPLOAD_STORAGE_DIR")
    if not storage_root or not Path(storage_root).is_absolute():
        parser.error("UPLOAD_STORAGE_DIR must be set to the absolute retained root")
    root = Path(storage_root)
    if args.apply and not all((args.expected_digest, args.actor, args.reason)):
        parser.error("Applying requires --expected-digest, --actor and --reason")
    if args.apply and args.output:
        parser.error("--output is only available for a read-only measurement")
    if not args.apply and args.output is None:
        parser.error("Read-only measurement requires --output with a new directory")
    if not args.apply and any((args.expected_digest, args.actor, args.reason)):
        parser.error("Apply options cannot be used with a read-only measurement")
    plan = RetainedStoragePlan.model_validate_json(_read(args.apply)) if args.apply else None
    if plan is not None and plan.workspace_id != args.workspace:
        parser.error("Plan workspace differs from the explicit workspace")

    engine = create_engine(database_url)
    try:
        if plan is None:
            with engine.connect() as connection:
                connection = connection.execution_options(
                    isolation_level="REPEATABLE READ", postgresql_readonly=True
                )
                with Session(bind=connection, autoflush=False) as db:
                    with transaction_budget(
                        db.connection(),
                        timeout_ms=MEASUREMENT_SECONDS * 1000,
                        statement_timeout_ms=5000,
                        lock_timeout_ms=250,
                    ):
                        report = write_measurement(
                            db,
                            workspace_id=args.workspace,
                            storage_root=root,
                            output=args.output,
                            deadline=monotonic() + MEASUREMENT_SECONDS,
                        )
        else:
            with retained_file_exclusion(root, whole_volume=True):
                with engine.connect() as connection:
                    with Session(bind=connection, autoflush=False) as db:
                        with transaction_budget(
                            db.connection(),
                            timeout_ms=10_000,
                            statement_timeout_ms=5000,
                            lock_timeout_ms=250,
                        ):
                            result = apply_plan(
                                db,
                                plan,
                                storage_root=root,
                                expected_digest=args.expected_digest,
                                actor=args.actor,
                                reason=args.reason,
                            )
                            db.commit()
                report = result.model_dump(mode="json")
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
