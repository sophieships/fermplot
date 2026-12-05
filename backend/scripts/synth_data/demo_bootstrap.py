"""Fixed, workspace-explicit demo-data bootstrap profiles."""

from __future__ import annotations

import subprocess
from functools import partial
from pathlib import Path

from sqlalchemy.orm import Session

from app.db.corpus.loader import _load_corpus
from app.models.domain import Workspace
from scripts.synth_data.campaign_factory import build_campaign
from scripts.synth_data.demo_recipes import SANDBOX_MANIFEST
from scripts.synth_data.load_corpus import CorpusLoadSummary, load_corpus
from scripts.synth_data.models import RunRecipe
from scripts.synth_data.simulator import simulate_campaign

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPOSITORY_DIR = BACKEND_DIR.parent
PREVIEW_MANIFEST = BACKEND_DIR / "sample-data" / "v3" / "company_history_preview" / "manifest.jsonl"
FULL_CORPUS_DIR = BACKEND_DIR / "generated-data" / "company_history_1k"
FULL_MANIFEST = FULL_CORPUS_DIR / "manifest.jsonl"
PROFILE_MANIFESTS = {
    "sandbox": SANDBOX_MANIFEST,
    "company-preview": PREVIEW_MANIFEST,
    "company-full": FULL_MANIFEST,
}


def bootstrap_profile(
    db: Session,
    *,
    profile: str,
    workspace: Workspace,
    actor: str,
    timezone_name: str = "America/Los_Angeles",
    dry_run: bool = False,
    storage_root: Path | None = None,
) -> CorpusLoadSummary | None:
    """Load one fixed profile, generating the ignored full corpus when needed."""
    if profile not in PROFILE_MANIFESTS:
        raise ValueError(f"unknown demo profile: {profile}")
    manifest_path = PROFILE_MANIFESTS[profile]
    if profile == "company-full" and not manifest_path.exists():
        _require_ignored_full_corpus_path()
        if dry_run:
            print(
                f"would generate company_history_1k at {FULL_CORPUS_DIR} "
                "before validating/loading it"
            )
            return None
        simulate_campaign(
            build_campaign("company_history_1k"),
            RunRecipe(),
            FULL_CORPUS_DIR,
        )
    load = (
        partial(_load_corpus, development_preview=True)
        if profile == "company-preview"
        else load_corpus
    )
    return load(
        db,
        manifest_path,
        workspace=workspace,
        actor=actor,
        timezone_name=timezone_name,
        dry_run=dry_run,
        storage_root=storage_root,
    )


def _require_ignored_full_corpus_path(corpus_dir: Path | None = None) -> None:
    # Resolved here, not as a default argument, so a test that rebinds FULL_CORPUS_DIR is honoured.
    target = FULL_CORPUS_DIR if corpus_dir is None else corpus_dir
    probe = target / ".git-ignore-probe"
    result = subprocess.run(
        ["git", "check-ignore", "--quiet", "--", str(probe)],
        cwd=REPOSITORY_DIR,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"refusing company corpus generation: {target} is not ignored by git")
