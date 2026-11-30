"""Shared workspace seeds and one-entry corpus manifests for ingestion tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.corpus.fingerprint import (
    entry_fingerprint as _entry_fingerprint,
)
from app.db.corpus.fingerprint import (
    manifest_fingerprint_payload as _manifest_fingerprint_payload,
)
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.seeds.runner import seed_metrics
from app.models.domain import DataSource, Workspace

PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"


def _seed_workspace(db: Session, slug: str = "corpus-loader") -> Workspace:
    seed_metrics(db)
    workspace = Workspace(slug=slug, name=slug.replace("-", " ").title(), status="active")
    db.add(workspace)
    db.commit()
    return workspace


def _one_entry_manifest(
    tmp_path: Path,
    *,
    corpus_name: str = "acceptance-corpus",
    appended_newlines: int = 0,
    renamed: dict[str, str] | None = None,
    changes: dict[str, Any] | None = None,
) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    source_entry = json.loads((PREVIEW_DIR / "manifest.jsonl").read_text().splitlines()[0])
    csv_source = PREVIEW_DIR / source_entry["csv_path"]
    truth_source = PREVIEW_DIR / source_entry["truth_path"]
    csv_path = tmp_path / csv_source.name
    truth_path = tmp_path / truth_source.name
    csv_path.write_bytes(csv_source.read_bytes())
    truth_path.write_bytes(truth_source.read_bytes())
    if appended_newlines:
        csv_path.write_bytes(csv_path.read_bytes() + b"\n" * appended_newlines)
    for column, name in (renamed or {}).items():
        for path in (csv_path, truth_path):
            path.write_text(path.read_text().replace(column, name))

    entry = dict(source_entry)
    entry.update(
        corpus_name=corpus_name,
        campaign=corpus_name,
        expected_run_count=1,
        csv_path=csv_path.name,
        truth_path=truth_path.name,
        csv_sha256=hashlib.sha256(csv_path.read_bytes()).hexdigest(),
        truth_sha256=hashlib.sha256(truth_path.read_bytes()).hexdigest(),
        corpus_fingerprint="0" * 64,
        entry_fingerprint="0" * 64,
    )
    entry.update(changes or {})
    manifest = SyntheticRunManifest.model_validate(entry)
    manifest = manifest.model_copy(update={"entry_fingerprint": _entry_fingerprint(manifest)})
    corpus_fingerprint = canonical_digest([_manifest_fingerprint_payload(manifest)], ASCII_COMPACT)
    manifest = manifest.model_copy(update={"corpus_fingerprint": corpus_fingerprint})
    path = tmp_path / "manifest.jsonl"
    path.write_text(manifest.model_dump_json() + "\n")
    return path


def _source_kinds(db: Session) -> list[str]:
    return sorted(kind for (kind,) in db.query(DataSource.source_kind))
