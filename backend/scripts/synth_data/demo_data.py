"""Bootstrap or reset one explicit local demo-data workspace."""

from __future__ import annotations

import argparse
import os
import sys

from app.db.corpus.loader import PreviewRefreshBlocked
from app.db.corpus.workspace import resolve_workspace
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    DEVELOPMENT_SANDBOX_ID,
    WORKSPACES,
)
from app.models.domain import Workspace
from app.services.retained_storage import RetainedStorageError
from scripts.synth_data.demo_bootstrap import PROFILE_MANIFESTS, bootstrap_profile
from scripts.synth_data.demo_reset import ResetInventory, reset_workspace

DEMO_WORKSPACES = {seed.id: seed for seed in WORKSPACES}
PROFILE_WORKSPACES = {
    "sandbox": DEVELOPMENT_SANDBOX_ID,
    "company-preview": COMPANY_HISTORY_ID,
    "company-full": COMPANY_HISTORY_ID,
}


def require_demo_environment() -> None:
    """Refuse demo-data commands outside the explicit development runtime."""
    if os.getenv("ENV") != "development":
        raise RuntimeError("Demo data commands require ENV=development")


def require_demo_target(workspace: Workspace, *, profile: str | None = None) -> None:
    """Restrict demo commands to their stable active development workspace."""
    seed = DEMO_WORKSPACES.get(workspace.id)
    if seed is None or workspace.slug != seed.slug:
        raise ValueError("demo target must be a stable seeded development workspace")
    if workspace.status != "active":
        raise ValueError(f"demo target {workspace.slug!r} must be active")
    if profile is not None and PROFILE_WORKSPACES[profile] != workspace.id:
        raise ValueError(f"profile {profile!r} cannot target workspace {workspace.slug!r}")


def _print_inventory(inventory: ResetInventory, *, prefix: str) -> None:
    print(f"{prefix} workspace {inventory.workspace_slug} ({inventory.workspace_id})")
    for name, count in inventory.counts.items():
        print(f"  {name}: {count}")
    print(f"  preserved memberships: {inventory.membership_count}")
    print(f"  preserved audit rows: {inventory.audit_count}")


def main() -> None:
    """Run an explicit bootstrap or confirmed reset."""
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    bootstrap = subparsers.add_parser("bootstrap")
    bootstrap.add_argument(
        "--profile",
        choices=tuple(PROFILE_MANIFESTS),
        required=True,
    )
    bootstrap.add_argument("--workspace", required=True)
    bootstrap.add_argument("--actor", required=True)
    bootstrap.add_argument("--timezone", default="America/Los_Angeles")
    bootstrap.add_argument("--dry-run", action="store_true")

    reset = subparsers.add_parser("reset")
    reset.add_argument("--workspace", required=True)
    reset.add_argument("--confirm")
    reset.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    require_demo_environment()

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        workspace = resolve_workspace(db, args.workspace)
        if args.command == "bootstrap":
            require_demo_target(workspace, profile=args.profile)
            summary = bootstrap_profile(
                db,
                profile=args.profile,
                workspace=workspace,
                actor=args.actor,
                timezone_name=args.timezone,
                dry_run=args.dry_run,
            )
            if summary is not None:
                if summary.previous_fingerprint is not None:
                    print(
                        f"Refreshed {summary.corpus_name} in {workspace.slug} "
                        f"from fingerprint {summary.previous_fingerprint} "
                        f"to {summary.corpus_fingerprint}"
                    )
                verb = "validated" if args.dry_run else "loaded"
                print(
                    f"{verb} {summary.corpus_name}: created={summary.created} "
                    f"adopted={summary.adopted} skipped={summary.skipped} "
                    f"failed={summary.failed} expected={summary.expected} "
                    f"expected_measurements={summary.expected_measurements} "
                    f"generator_revision={summary.generator_revision} "
                    f"corpus_fingerprint={summary.corpus_fingerprint}"
                )
                for warning in summary.warnings:
                    print(f"  warning: {warning}", file=sys.stderr)
                if summary.errors:
                    raise SystemExit(1)
        else:
            require_demo_target(workspace)
            inventory = reset_workspace(
                db,
                workspace=workspace,
                confirmation=args.confirm,
                dry_run=args.dry_run,
            )
            _print_inventory(
                inventory,
                prefix="would reset" if args.dry_run else "reset",
            )
            if inventory.cleanup_errors:
                for error in inventory.cleanup_errors:
                    print(f"  cleanup error: {error}")
                raise SystemExit(1)
    except PreviewRefreshBlocked as exc:
        db.rollback()
        print(exc, file=sys.stderr)
    except RetainedStorageError as exc:
        db.rollback()
        print(f"Refusing {args.command}: retained scientific evidence ({exc})", file=sys.stderr)
        raise SystemExit(2) from None
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
