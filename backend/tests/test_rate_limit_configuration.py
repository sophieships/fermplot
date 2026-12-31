"""Rate configuration and complete route admission coverage."""

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.core

BACKEND_DIR = Path(__file__).resolve().parents[1]
ENDPOINTS_DIR = BACKEND_DIR / "app" / "api" / "endpoints"

ROUTER_METHODS = {"get", "post", "put", "patch", "delete"}
RATE_LIMIT_CONSTANTS = {
    "UPLOAD_LIMIT": "RATE_LIMIT_UPLOAD",
    "STAGE_LIMIT": "RATE_LIMIT_STAGE",
    "DATA_LIMIT": "RATE_LIMIT_DATA",
    "WRITE_LIMIT": "RATE_LIMIT_WRITE",
    "AUTH_LIMIT": "RATE_LIMIT_AUTH",
    "LOGIN_LIMIT": "RATE_LIMIT_LOGIN",
    "ACCESS_REQUEST_LIMIT": "RATE_LIMIT_ACCESS_REQUEST",
    "PASSWORD_RESET_LIMIT": "RATE_LIMIT_PASSWORD_RESET",
    "QUERY_LIMIT": "RATE_LIMIT_QUERY",
    "EXPORT_LIMIT": "RATE_LIMIT_EXPORT",
}


def _parse_python(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"))


def _is_router_decorator(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "router"
        and node.func.attr in ROUTER_METHODS
    )


def _is_limit_decorator(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "limiter"
        and node.func.attr in {"limit", "shared_limit"}
    )


def test_data_budget_configuration_is_read_at_import_and_rejects_invalid_values():
    environment = {key: value for key, value in os.environ.items() if key != "RATE_LIMIT_DATA"}
    command = [
        sys.executable,
        "-c",
        "from app.core.rate_limit import DATA_LIMIT; print(DATA_LIMIT)",
    ]
    for override, expected in (
        (None, "100/minute"),
        ("2/minute", "2/minute"),
        ("2/fortnight", None),
    ):
        selected = environment if override is None else {**environment, "RATE_LIMIT_DATA": override}
        result = subprocess.run(command, env=selected, capture_output=True, check=False, text=True)
        if expected is None:
            assert result.returncode != 0 and "Invalid RATE_LIMIT_DATA" in result.stderr
        else:
            assert result.returncode == 0, result.stderr
            assert result.stdout.strip() == expected


def test_a_lab_install_accepts_a_folder_of_files_and_keeps_its_own_limit():
    names = ("RATE_LIMIT_UPLOAD", "RATE_LIMIT_QUERY", "FERMPLOT_LAB_INSTALL")
    environment = {key: value for key, value in os.environ.items() if key not in names}
    script = "from app.core.rate_limit import QUERY_LIMIT, UPLOAD_LIMIT; print(UPLOAD_LIMIT, QUERY_LIMIT)"
    lab = {"FERMPLOT_LAB_INSTALL": "1"}
    for settings, expected in (
        ({}, "5/minute 20/minute"),
        (lab, "60/minute 120/minute"),
        ({**lab, "RATE_LIMIT_UPLOAD": "9/minute"}, "9/minute 120/minute"),
    ):
        result = subprocess.run(
            [sys.executable, "-c", script],
            env={**environment, **settings},
            capture_output=True,
            check=True,
            text=True,
        )
        assert result.stdout.strip() == expected


def test_all_api_routes_use_named_rate_limit_constants():
    failures: list[str] = []

    for path in sorted(ENDPOINTS_DIR.glob("*.py")):
        if path.name == "__init__.py":
            continue

        module = _parse_python(path)
        for node in module.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not any(_is_router_decorator(decorator) for decorator in node.decorator_list):
                continue

            limit_decorators = [
                decorator for decorator in node.decorator_list if _is_limit_decorator(decorator)
            ]
            if not limit_decorators:
                failures.append(f"{path.name}:{node.name} is missing a rate limit")
                continue

            if len(limit_decorators) > 1:
                failures.append(f"{path.name}:{node.name} has multiple rate limit decorators")
                continue

            limit_decorator = limit_decorators[0]
            if len(limit_decorator.args) != 1:
                failures.append(f"{path.name}:{node.name} must pass exactly one limit constant")
                continue

            limit_arg = limit_decorator.args[0]
            if not isinstance(limit_arg, ast.Name):
                failures.append(
                    f"{path.name}:{node.name} must use a named constant, not a literal rate string"
                )
                continue

            if limit_arg.id not in RATE_LIMIT_CONSTANTS:
                failures.append(
                    f"{path.name}:{node.name} uses unsupported rate limit constant {limit_arg.id}"
                )

    assert not failures, "\n".join(failures)
