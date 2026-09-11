"""Scripted preview child: the real handshake, timer and guard, scripted work after GO.

``PREVIEW_CHILD_MODE`` selects the behaviour. Every mode uses the production guard,
control engine and backend registration, so the preview supervisor drives exactly the
paths it drives in production.
"""

import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from sqlalchemy import text

from app.schemas.response_preview import PreviewChildFailure
from app.workers import preview_child
from app.workers.preview_control import PreviewGuard
from app.workers.response_control import AttemptRefused, control_engine


def scripted(claim, *, database_url, storage_root, stop):
    """Run the selected containment scenario and report like the production preview child."""
    mode = os.environ["PREVIEW_CHILD_MODE"]
    control = control_engine(database_url, f"fermplot-preview-control:{claim.preview_id}")
    science = control_engine(database_url, f"fermplot-preview:{claim.preview_id}")
    remaining = (claim.deadline_at - datetime.now(timezone.utc)).total_seconds()
    guard = PreviewGuard(control, claim, stop=stop, deadline_monotonic=monotonic() + remaining)
    try:
        if mode == "slow_count":
            with science.connect() as connection:
                connection.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                )
                connection.execute(text("SET LOCAL statement_timeout = '60s'"))
                guard.register_backend(connection)
                connection.execute(text("SELECT pg_sleep(600)"))
            guard.clear_backend()
            return PreviewChildFailure(code="preview_internal_error")
        with science.connect() as connection:
            guard.register_backend(connection)
            if mode == "short_statements":
                for _ in range(1_000_000):
                    connection.execute(text("SELECT 1"))
                    guard.check_active()
            else:
                connection.execute(text("SELECT 1"))
        guard.clear_backend()
        if mode == "spin_cooperative":
            if marker := os.environ.get("PREVIEW_RUNNING_MARKER"):
                Path(marker).touch()
            while True:
                guard.check_active()
                sum(range(10_000))
        if mode == "spin_uncooperative":
            while True:
                sum(range(10_000))
        if mode == "unframed_report":
            while True:
                sys.stdout.write("x" * 65536)
                sys.stdout.flush()
        raise RuntimeError(f"unknown preview containment mode {mode}")
    except AttemptRefused as exc:
        return PreviewChildFailure(code=exc.code)
    finally:
        science.dispose()
        control.dispose()


def main() -> int:
    """Delay the identity report when asked, then run the real handshake."""
    delay = float(os.environ.get("PREVIEW_IDENTITY_DELAY_SECONDS", "0"))
    if delay:
        time.sleep(delay)
    return preview_child.main(run=scripted)


if __name__ == "__main__":
    sys.exit(main())
