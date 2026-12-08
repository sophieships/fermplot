"""Inventory a workspace's historical units, apply one reviewed manifest or restamp evidence."""

import argparse
import json
import os
import tempfile
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from time import monotonic
from typing import TypedDict
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.db._files import read_bounded_text, write_private_text
from app.db.engines import create_utc_engine
from app.db.transaction_budget import transaction_budget
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.scientific_readiness import ReadinessBatch
from app.services.audit_context import AuditContext
from app.services.scientific_readiness import (
    ReadinessInventory,
    apply_readiness_batch,
    readiness_counts,
    readiness_digest,
)
from app.services.unit_evidence_restamp import restamp_superseded_evidence

DOCUMENT_BYTE_LIMIT = 4 * 1024 * 1024
INVENTORY_BYTE_LIMIT = 256 * 1024 * 1024


class _InventoryHeader(TypedDict):
    schema_version: int
    completed: bool
    workspace_id: str
    database_revision: str
    catalogue_fingerprint: str
    plan_digest: str
    counts: dict[str, int]


class _InventorySummary(_InventoryHeader):
    manifest_count: int
    inventory_digest: str


def _read(path: Path) -> str:
    return read_bounded_text(
        path, byte_limit=DOCUMENT_BYTE_LIMIT, size_error="Review document exceeds 4 MiB"
    )


def write_inventory(
    db: Session, workspace_id: UUID, plan: PilotCataloguePlan, output: Path
) -> _InventorySummary:
    """Publish a complete private inventory directory only after a coherent scan succeeds."""
    if output.exists():
        raise ValueError("Inventory output already exists; choose a new directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    inventory = ReadinessInventory(db, workspace_id, plan, deadline=monotonic() + 60)
    schema_revision = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    with tempfile.TemporaryDirectory(prefix=".scientific-readiness-", dir=output.parent) as staging:
        manifests = []
        total_bytes = 0

        def write_batches() -> Iterator[ReadinessBatch]:
            nonlocal total_bytes
            for batch in inventory.batches():
                inventory.check_budget()
                digest = readiness_digest(batch.model_dump(mode="json"))
                name = f"{digest}.json"
                payload = batch.model_dump_json(indent=2)
                total_bytes += len(payload.encode())
                if total_bytes > INVENTORY_BYTE_LIMIT:
                    raise ValueError("Inventory exceeds 256 MiB; inventory smaller workspaces")
                write_private_text(Path(staging) / name, payload)
                manifests.append(
                    {"file": name, "digest": digest, "observations": len(batch.observations)}
                )
                yield batch

        counts = readiness_counts(write_batches())
        report: _InventoryHeader = {
            "schema_version": 2,
            "completed": True,
            "workspace_id": str(workspace_id),
            "database_revision": schema_revision,
            "catalogue_fingerprint": inventory.catalogue_fingerprint,
            "plan_digest": inventory.plan_digest,
            "counts": counts,
        }
        document = {**report, "manifests": manifests}
        write_private_text(
            Path(staging) / "inventory.json", json.dumps(document, indent=2, sort_keys=True)
        )
        inventory.check_budget()
        db.commit()
        os.rename(staging, output)
    return {
        **report,
        "manifest_count": len(manifests),
        "inventory_digest": readiness_digest(document),
    }


def restamp_workspace(
    engine: Engine,
    workspace_id: UUID,
    plan: PilotCataloguePlan,
    *,
    ctx: AuditContext | None,
    reason: str | None,
) -> dict[str, object]:
    """Restamp superseded evidence one committed run page at a time and total the pages."""
    totals: Counter[str] = Counter()
    pages = examined = restamped = 0
    after = None
    while True:
        with engine.connect() as connection:
            connection = connection.execution_options(
                isolation_level="REPEATABLE READ",
                postgresql_readonly=ctx is None,
            )
            with Session(bind=connection, autoflush=False) as db:
                with transaction_budget(
                    db.connection(),
                    timeout_ms=10_000,
                    statement_timeout_ms=5000,
                    lock_timeout_ms=250,
                ):
                    page = restamp_superseded_evidence(
                        db,
                        workspace_id,
                        plan,
                        after=after,
                        ctx=ctx,
                        reason=reason,
                        deadline=monotonic() + 10,
                    )
                    db.commit()
        if page["last_key"] is None:
            break
        pages += 1
        examined += page["examined"]
        restamped += page["restamped"]
        totals.update(page["reasons"])
        after = tuple(UUID(value) for value in page["last_key"])
    return {
        "applied": ctx is not None,
        "workspace_id": str(workspace_id),
        "pages": pages,
        "examined": examined,
        "restamped": restamped,
        "still_stale": dict(sorted(totals.items())),
    }


def main() -> int:
    """Require an explicit database, workspace, approval and review digest for every apply."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=UUID, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Read-only inventory (default)")
    mode.add_argument("--apply", type=Path, help="One reviewed manifest, at most 1000 observations")
    mode.add_argument(
        "--restamp-dry-run",
        action="store_true",
        help="Count stale unit evidence that still holds under the current catalog",
    )
    mode.add_argument(
        "--restamp-apply",
        action="store_true",
        help="Stamp the current per-metric fingerprint on stale evidence that still holds",
    )
    parser.add_argument("--output", type=Path, help="New directory for the read-only inventory")
    parser.add_argument("--expected-digest")
    parser.add_argument("--actor")
    parser.add_argument("--reason")
    parser.add_argument("--enqueue-repair", action="store_true")
    args = parser.parse_args()
    database_url = os.environ.get("MIGRATION_DATABASE_URL")
    if database_url in (None, ""):
        parser.error("MIGRATION_DATABASE_URL is required")
    restamp = args.restamp_dry_run or args.restamp_apply
    if restamp and any((args.output, args.expected_digest, args.enqueue_repair)):
        parser.error("Restamping takes only --workspace, --plan, --actor and --reason")
    if args.restamp_apply and not all((args.actor, args.reason)):
        parser.error("Applying a restamp requires --actor and --reason")
    if args.restamp_dry_run and any((args.actor, args.reason)):
        parser.error("A restamp dry run takes no --actor or --reason")
    if args.apply and not all((args.expected_digest, args.actor, args.reason)):
        parser.error("Applying requires --expected-digest, --actor and --reason")
    if args.apply and args.output:
        parser.error("--output is only available for a read-only inventory")
    if restamp:
        plan = PilotCataloguePlan.model_validate_json(_read(args.plan))
        engine = create_utc_engine(database_url)
        try:
            report = restamp_workspace(
                engine,
                args.workspace,
                plan,
                ctx=AuditContext(actor_name=args.actor.strip(), source="system")
                if args.restamp_apply
                else None,
                reason=args.reason,
            )
        finally:
            engine.dispose()
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    if not args.apply and args.output is None:
        parser.error("Read-only inventory requires --output with a new directory")
    if not args.apply and any((args.expected_digest, args.actor, args.reason, args.enqueue_repair)):
        parser.error("Apply options cannot be used with read-only inventory")
    plan = PilotCataloguePlan.model_validate_json(_read(args.plan))
    batch = ReadinessBatch.model_validate_json(_read(args.apply)) if args.apply else None
    if batch is not None and batch.workspace_id != args.workspace:
        parser.error("Manifest workspace differs from the explicit workspace")
    engine = create_utc_engine(database_url)
    try:
        with engine.connect() as connection:
            connection = connection.execution_options(
                isolation_level="REPEATABLE READ",
                postgresql_readonly=batch is None,
            )
            with Session(bind=connection, autoflush=False) as db:
                timeout_ms = 10_000 if batch is not None else 60_000
                with transaction_budget(
                    db.connection(),
                    timeout_ms=timeout_ms,
                    statement_timeout_ms=5000,
                    lock_timeout_ms=250,
                ):
                    if batch is None:
                        report = write_inventory(db, args.workspace, plan, args.output)
                    else:
                        report = apply_readiness_batch(
                            db,
                            batch,
                            plan,
                            expected_digest=args.expected_digest,
                            ctx=AuditContext(
                                actor_name=args.actor.strip(),
                                source="system",
                                request_id=args.expected_digest[:32],
                            ),
                            reason=args.reason,
                            enqueue_repair=args.enqueue_repair,
                            deadline=monotonic() + timeout_ms / 1000,
                        )
                        db.commit()
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
