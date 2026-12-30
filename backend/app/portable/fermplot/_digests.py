"""Load the shared digest primitives in the repository or from the built wheel."""

from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from types import ModuleType


def load_digests() -> ModuleType:
    """Return ``app.core.digests`` without leaving its root on ``sys.path``."""
    try:
        return import_module("app.core.digests")
    except ModuleNotFoundError:
        bundled = Path(__file__).with_name("_readers")
        root = bundled if bundled.is_dir() else Path(__file__).resolve().parents[3]
        sys.path.insert(0, str(root))
        try:
            return import_module("app.core.digests")
        finally:
            sys.path.remove(str(root))
