"""Build the static import graph over the modules in ``frontend/src``."""

from __future__ import annotations

import re
from pathlib import Path

from ci_changed import FRONTEND_SOURCE_SUFFIXES

REPO_ROOT = Path(__file__).resolve().parents[1]
FRONTEND = REPO_ROOT / "frontend"

_IMPORT_RE = re.compile(
    r"""(?:^|\n)\s*(?:import|export)[^'"]*?from\s*['"]([^'"]+)['"]|"""
    r"""(?:vi\.mock|vi\.doMock|require)\(\s*['"]([^'"]+)['"]|"""
    r"""import\(\s*['"]([^'"]+)['"]|"""
    r"""(?:^|\n)\s*import\s*['"]([^'"]+)['"]""",
)
ROUTER = FRONTEND / "src" / "router.tsx"
_TS_SUFFIXES = (".ts", ".tsx", "/index.ts", "/index.tsx", ".js", ".jsx")


def resolve_frontend_import(source: Path, specifier: str) -> Path | None:
    """Resolve a relative or ``@/`` import to a file under ``frontend/src``."""
    if specifier.startswith("@/"):
        base = FRONTEND / "src" / specifier[2:]
    elif specifier.startswith("."):
        base = (source.parent / specifier).resolve()
    else:
        return None
    for candidate in (base, *(Path(str(base) + suffix) for suffix in _TS_SUFFIXES)):
        if candidate.is_file():
            return candidate
    return None


def frontend_graph() -> dict[str, set[str]]:
    """Map every ``frontend/src`` module (repo-relative) to the src modules it imports."""
    graph: dict[str, set[str]] = {}
    for path in (FRONTEND / "src").rglob("*"):
        if path.suffix not in FRONTEND_SOURCE_SUFFIXES or not path.is_file():
            continue
        try:
            text = path.read_text()
        except OSError:
            continue
        edges: set[str] = set()
        for match in _IMPORT_RE.finditer(text):
            # A page loads only when a router renders it. View tests import the app's router
            # for its location state and render no page, so its lazy pages are no edge of theirs.
            if path == ROUTER and match.group(3) is not None:
                continue
            specifier = next(group for group in match.groups() if group is not None)
            target = resolve_frontend_import(path, specifier)
            if target is not None:
                edges.add(str(target.relative_to(REPO_ROOT)))
        graph[str(path.relative_to(REPO_ROOT))] = edges
    return graph
