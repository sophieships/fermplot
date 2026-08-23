"""Structural tests for environment-driven API rate limits."""

import ast
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]
ENDPOINTS_DIR = BACKEND_DIR / "app" / "api" / "endpoints"
RATE_LIMIT_FILE = BACKEND_DIR / "app" / "core" / "rate_limit.py"
ENV_EXAMPLE_FILE = BACKEND_DIR.parent / ".env.example"
README_FILE = BACKEND_DIR / "README.md"

ROUTER_METHODS = {"get", "post", "put", "patch", "delete"}
RATE_LIMIT_CONSTANTS = {
    "UPLOAD_LIMIT": "RATE_LIMIT_UPLOAD",
    "DATA_LIMIT": "RATE_LIMIT_DATA",
    "WRITE_LIMIT": "RATE_LIMIT_WRITE",
    "AUTH_LIMIT": "RATE_LIMIT_AUTH",
    "LOGIN_LIMIT": "RATE_LIMIT_LOGIN",
    "ACCESS_REQUEST_LIMIT": "RATE_LIMIT_ACCESS_REQUEST",
    "PASSWORD_RESET_LIMIT": "RATE_LIMIT_PASSWORD_RESET",
    "QUERY_LIMIT": "RATE_LIMIT_QUERY",
    "VERIFY_LIMIT": "RATE_LIMIT_VERIFY",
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
        and node.func.attr == "limit"
    )


def test_rate_limit_constants_use_env_defaults():
    module = _parse_python(RATE_LIMIT_FILE)
    assignments = {}

    for node in module.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name):
                assignments[target.id] = node.value

    for constant_name, env_name in RATE_LIMIT_CONSTANTS.items():
        value = assignments.get(constant_name)
        assert isinstance(value, ast.Call), f"{constant_name} must be assigned via os.getenv"
        assert isinstance(value.func, ast.Attribute)
        assert isinstance(value.func.value, ast.Name)
        assert value.func.value.id == "os"
        assert value.func.attr == "getenv"
        assert len(value.args) == 2, f"{constant_name} must define an env var and default"
        assert isinstance(value.args[0], ast.Constant)
        assert value.args[0].value == env_name
        assert isinstance(value.args[1], ast.Constant)
        assert isinstance(value.args[1].value, str)
        assert "/" in value.args[1].value, f"{constant_name} default must be a SlowAPI rate string"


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
                failures.append(f"{path.name}:{node.name} is missing @limiter.limit(...)")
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


def test_env_example_documents_all_rate_limit_variables():
    env_example = ENV_EXAMPLE_FILE.read_text(encoding="utf-8")

    for env_name in RATE_LIMIT_CONSTANTS.values():
        assert f"{env_name}=" in env_example


def test_backend_readme_documents_rate_limiting():
    readme = README_FILE.read_text(encoding="utf-8")

    assert "## Environment Configuration" in readme
    assert "### Rate Limiting" in readme

    for env_name in RATE_LIMIT_CONSTANTS.values():
        assert env_name in readme
