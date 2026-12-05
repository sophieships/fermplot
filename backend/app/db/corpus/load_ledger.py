"""Prepare the ledger transaction for a resumable corpus load."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.corpus.preview_purge import PreviewDependency, purge_preview
from app.models.domain import CorpusLoad, CorpusLoadItem, Workspace


class PreviewRefreshBlocked(RuntimeError):
    """An existing dependency keeps the old development preview in place."""


def expected_measurement_total(entries: list[dict[str, Any]]) -> int | None:
    """Return the total when every manifest entry declares a measurement count."""
    total = 0
    for entry in entries:
        count: int | None = entry.get("expected_measurement_count")
        if count is None:
            return None
        total += count
    return total


def prepare_load_ledger(
    db: Session,
    *,
    workspace: Workspace,
    actor: str,
    entries: list[dict[str, Any]],
    expected_measurements: int | None,
    warnings: list[str],
    development_preview: bool,
    storage_root: Path,
) -> tuple[CorpusLoad | None, str | None]:
    """Stage a ledger and any preview replacement under the caller's workspace lock."""
    first = entries[0]
    ledger = db.scalar(
        select(CorpusLoad).where(
            CorpusLoad.workspace_id == workspace.id,
            CorpusLoad.corpus_name == first["corpus_name"],
        )
    )
    previous_fingerprint = None
    if ledger is not None and ledger.corpus_fingerprint != first["corpus_fingerprint"]:
        if not development_preview:
            raise RuntimeError(
                f"corpus {first['corpus_name']!r} already exists with a different fingerprint; "
                "load_demo_corpus --replace loads it into a fresh workspace"
            )
        previous_fingerprint = ledger.corpus_fingerprint
        try:
            purge_preview(db, ledger, storage_root=storage_root)
        except PreviewDependency as exc:
            raise PreviewRefreshBlocked(
                f"Kept {ledger.corpus_name} at fingerprint {previous_fingerprint}; "
                f"refresh to {first['corpus_fingerprint']} blocked by {exc}"
            ) from exc
        ledger = None
    if ledger is None:
        ledger = CorpusLoad(
            workspace_id=workspace.id,
            corpus_name=first["corpus_name"],
            corpus_fingerprint=first["corpus_fingerprint"],
            manifest_schema_version=first["manifest_schema_version"],
            generator_revision=first["generator_revision"],
            expected_run_count=first["expected_run_count"],
            expected_measurement_count=expected_measurements,
            actor_label=actor,
            status="running",
        )
        db.add(ledger)
        db.flush()
        db.add_all(
            [
                CorpusLoadItem(
                    workspace_id=workspace.id,
                    corpus_load_id=ledger.id,
                    corpus_run_key=entry["corpus_run_key"],
                    entry_fingerprint=entry["entry_fingerprint"],
                    csv_sha256=entry["csv_sha256"],
                    truth_sha256=entry.get("truth_sha256"),
                )
                for entry in entries
            ]
        )
    elif ledger.expected_run_count != first["expected_run_count"]:
        raise RuntimeError("existing corpus ledger has a different expected run count")
    elif ledger.expected_measurement_count != expected_measurements:
        raise RuntimeError("existing corpus ledger has a different measurement inventory")
    elif development_preview and ledger.status == "completed" and not _has_missing_run(db, ledger):
        return None, None
    elif ledger.status == "running":
        warnings.append(f"took over corpus load {ledger.id} left running by {ledger.actor_label!r}")
    ledger.actor_label = actor
    ledger.status = "running"
    ledger.completed_at = None
    return ledger, previous_fingerprint


def _has_missing_run(db: Session, ledger: CorpusLoad) -> bool:
    return (
        db.scalar(
            select(CorpusLoadItem.id)
            .where(CorpusLoadItem.corpus_load_id == ledger.id, CorpusLoadItem.run_id.is_(None))
            .limit(1)
        )
        is not None
    )
