"""Truth JSON writer for synthetic data artifacts."""

from __future__ import annotations

import json
from pathlib import Path


def write_truth(path: Path, payload: dict[str, object]) -> None:
    """Write deterministic truth metadata."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
