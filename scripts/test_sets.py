"""Backend test sets the bounded gate chooses by rule rather than through the import graph."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from backend_import_graph import closure, import_names, module_name
from ci_changed import RELEASE_SCRIPTS, SCIENTIFIC_CASE_INPUTS, SCIENTIFIC_SPECIFICATIONS

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"
SCIENTIFIC_ROOTS = (
    "app.services.scientific_methods",
    "app.services.retained_execution",
    "app.services.balance.retained.resolve",
    "app.services.scientific_queries",
    "app.services.scientific_admission",
    "app.services.growth_window",
    "app.services.balance.evaluator",
)
SCIENTIFIC_DIRECT = ("app.services.scientific_readiness",)
GOLDEN_OPENAPI = REPO_ROOT / "docs/contracts/fixtures/golden/openapi.json"
CONFORMANCE = BACKEND / "tests" / "contract_conformance"
CONFORMANCE_SELECTION_CAP = 6
ANALYSIS_SCORING_TESTS = (
    "backend/tests/test_analysis_scoring.py",
    "backend/tests/test_analysis_scoring_campaigns.py",
    "backend/tests/test_synth_analysis_scoring.py",
)
ANALYSIS_SCORING = "backend/scripts/analysis_scoring/"


def _affected_scripts(scripts: list[Path]) -> set[str]:
    changed = {path.stem for path in scripts if len(path.parts) == 2 and path.suffix == ".py"}
    if not changed:
        return set()
    graph = {
        path.stem: import_names(path, ast.parse(path.read_text(), filename=str(path)))
        for path in (REPO_ROOT / "scripts").glob("*.py")
    }
    return changed | {name for name in graph if closure(graph, name) & changed}


def script_tests(paths: list[str]) -> list[str]:
    """Return tests that load a changed script, its directory or a script that imports it."""
    scripts = [Path(path) for path in paths if path.startswith("scripts/")]
    if not scripts:
        return []
    modules = _affected_scripts(scripts)
    names = [path.name for path in scripts]
    names += ["/".join(path.parts[:2]) for path in scripts if len(path.parts) > 2]
    names += [f"{module}.py" for module in modules]
    if RELEASE_SCRIPTS.intersection(paths):
        modules.add("tests.ops_host_fixtures")
    symbols = {module.rsplit(".", 1)[-1] for module in modules}

    def loads_script(test: Path) -> bool:
        source = test.read_text()
        if any(name in source for name in names):
            return True
        return any(symbol in source for symbol in symbols) and not modules.isdisjoint(
            import_names(test, ast.parse(source, filename=str(test)))
        )

    return sorted(
        str(test.relative_to(REPO_ROOT))
        for test in (BACKEND / "tests").glob("test_*.py")
        if loads_script(test)
    )


def fixture_reader_tests(paths: list[str]) -> list[str]:
    """Return the direct readers of changed backend and contract fixtures."""
    names = {
        Path(path).name for path in paths
        if path.startswith(("backend/tests/fixtures/", "docs/contracts/fixtures/"))
        and not path.endswith((".md", ".py"))
    }
    if not names:
        return []
    return [
        str(test.relative_to(REPO_ROOT))
        for test in (BACKEND / "tests").rglob("test_*.py")
        if (source := test.read_text()) and any(name in source for name in names)
    ]


def _marked_backend_tests(marker: str) -> list[str]:
    return sorted(
        str(path.relative_to(REPO_ROOT))
        for path in (BACKEND / "tests").rglob("test_*.py")
        if f"pytest.mark.{marker}" in path.read_text()
    )


def core_backend_tests() -> list[str]:
    """Return the test files that carry the ``core`` marker."""
    return _marked_backend_tests("core")


def tooling_backend_tests() -> list[str]:
    """Return the test files that carry the ``tooling`` marker."""
    return _marked_backend_tests("tooling")


def scientific_modules(graph: dict[str, set[str]]) -> set[str]:
    """Return the app modules whose change runs the scientific reference tests.

    They are the modules ``SCIENTIFIC_ROOTS`` import, directly or through others, and the
    ``SCIENTIFIC_DIRECT`` modules themselves. ``scientific_methods`` and
    ``retained_execution`` are the evaluator and the resolver; they hold
    ``EVALUATOR_VERSION`` and ``RESOLVER_VERSION``. ``balance.retained.resolve`` resolves the
    inputs to balance methods and holds ``BALANCE_RESOLVER_VERSION``. ``scientific_queries`` and
    ``scientific_admission`` are the public read path whose answers the regression records
    in each baseline's ``reads`` section. Growth windows, balances, closures and mass closures are
    explicit roots so changes to their calculation paths select the regression.
    The hand-kept list also selected ``scientific_readiness``. Its imports reach the
    upload API and layout readers, so following them would run the regression on most
    backend pull requests without a change to a regression result.
    """
    return {
        name for root in SCIENTIFIC_ROOTS
        for name in closure(graph, root) if name.split(".")[0] == "app"
    } | set(SCIENTIFIC_DIRECT)


def reference_backend_tests(paths: list[str], graph: dict[str, set[str]]) -> list[str]:
    """Return the reference test files when a diff reaches scientific inputs."""
    modules = scientific_modules(graph)
    for path in paths:
        if path.startswith(SCIENTIFIC_CASE_INPUTS) or module_name(REPO_ROOT / path) in modules:
            return _marked_backend_tests("reference")
    if SCIENTIFIC_SPECIFICATIONS in paths:
        return ["backend/tests/test_scientific_methods.py"]
    return []


def _with_submodules(graph: dict[str, set[str]], modules: set[str]) -> set[str]:
    """Return ``modules`` with every submodule of the packages among them."""
    return modules | {
        member for member in graph for package in modules if member.startswith(f"{package}.")
    }


def analysis_scoring_tests(paths: list[str], graph: dict[str, set[str]]) -> list[str]:
    """Return the analysis scoring tests for a change that can move a scored number.

    That is the harness, an app module it imports, or a service one of those imports. A
    package counts with its submodules, because its public module stands for them.
    """
    scored = _with_submodules(graph, {
        imported for name, imports in graph.items()
        if name.split(".")[:2] == ["scripts", "analysis_scoring"]
        for imported in imports if imported.startswith("app.") and imported in graph
    })
    scored |= _with_submodules(graph, {
        service for name in scored
        for service in graph[name] if service.startswith("app.services.") and service in graph
    })
    for path in paths:
        if path.startswith(ANALYSIS_SCORING) or module_name(REPO_ROOT / path) in scored:
            return list(ANALYSIS_SCORING_TESTS)
    return []


def _router_tags() -> dict[str, set[str]]:
    """Map each endpoint module ``app.main`` mounts to the OpenAPI tags it mounts under."""
    tree = ast.parse((BACKEND / "app" / "main.py").read_text())
    imported = {
        alias.asname or alias.name: f"{node.module}.{alias.name}"
        for node in tree.body if isinstance(node, ast.ImportFrom) and node.module
        for alias in node.names
    }
    tags: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "include_router"):
            continue
        router = node.args[0]
        owner = router.value if isinstance(router, ast.Attribute) else router
        module = imported.get(getattr(owner, "id", ""))
        for keyword in node.keywords:
            if module and keyword.arg == "tags" and isinstance(keyword.value, ast.List):
                tags.setdefault(module, set()).update(
                    value for element in keyword.value.elts
                    if isinstance(element, ast.Constant) and isinstance(value := element.value, str)
                )
    return tags


def _conformance_tags() -> dict[str, set[str]]:
    """Map each conformance module to the tags it sweeps and the tags of the routes it pins."""
    operation_tags: dict[str, set[str]] = {}
    for path, methods in json.loads(GOLDEN_OPENAPI.read_text())["paths"].items():
        for method, operation in methods.items():
            if not isinstance(operation, dict):
                continue
            for key in (path, f"{method.upper()} {path}"):
                operation_tags.setdefault(key, set()).update(operation.get("tags", ()))
    known = set().union(*operation_tags.values())
    shared = {
        f"tests.contract_conformance.{path.stem}": ast.parse(path.read_text(), filename=str(path))
        for path in CONFORMANCE.glob("_*.py")
    }
    tags: dict[str, set[str]] = {}
    for test in sorted(CONFORMANCE.glob("test_*.py")):
        tree = ast.parse(test.read_text())
        swept = {
            value
            for statement in ast.walk(tree) if isinstance(statement, ast.Assign | ast.Call)
            if any(
                isinstance(call, ast.Call) and getattr(call.func, "id", "") == "operations"
                for call in ast.walk(statement)
            )
            for node in ast.walk(statement)
            if isinstance(node, ast.Constant) and isinstance(value := node.value, str) and value in known
        }
        imports = import_names(test, tree)
        pinned = {
            tag
            for source in (tree, *(shared[name] for name in imports & shared.keys()))
            for node in ast.walk(source)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            for tag in operation_tags.get(node.value, ())
        }
        tags[str(test.relative_to(REPO_ROOT))] = swept | pinned
    return tags


def conformance_tests(paths: list[str], graph: dict[str, set[str]]) -> tuple[list[str], str | None]:
    """Return the conformance modules covering the routes a diff reaches, or all of them over the cap."""
    helpers = {CONFORMANCE / "conftest.py", CONFORMANCE / "_harness.py"}
    if any(REPO_ROOT / path in helpers for path in paths):
        return sorted(_conformance_tags()), "shared harness changed, running all conformance modules"
    changed = {
        name for path in paths if path.startswith("backend/app/")
        for name in [module_name(REPO_ROOT / path)] if name is not None
    }
    if not changed:
        return [], None
    routers = _router_tags()
    tags = {
        tag for module, mounted in routers.items()
        if changed & closure(graph, module) for tag in mounted
    }
    covering = _conformance_tags()
    selected = sorted(test for test, covered in covering.items() if covered & tags)
    if len(selected) > CONFORMANCE_SELECTION_CAP:
        return sorted(covering), (
            f"{len(selected)} conformance modules cover the changed routes, over the cap of "
            f"{CONFORMANCE_SELECTION_CAP}: all {len(covering)} conformance modules"
        )
    return selected, None
