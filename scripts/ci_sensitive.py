"""Decide which diffs must run their full lanes before merge."""

from __future__ import annotations

import ast
import json
import subprocess
from collections.abc import Callable

from ci_changed import GOLDEN_OPENAPI, OPENAPI_METHODS, resolve_openapi_ref

MIGRATIONS = "backend/alembic/"
# A release can invalidate stored data without changing the SQL schema.
DATA_GENERATION = "backend/app/core/data_generation.py"

# Returns a path's text at the merge base (None when absent there) and at the head.
DiffSides = Callable[[str], tuple[str | None, str]]


def _resolved(document: dict, item: dict) -> dict:
    while "$ref" in item:
        item = resolve_openapi_ref(document, item["$ref"])
    return item


def _required_fields(document: dict, schema: dict, seen: frozenset[str] = frozenset()) -> set[str]:
    """Return the top-level required fields, those of a union's variant prefixed with its name.

    The prefix keeps a field that one variant already requires from hiding the same field
    newly required by another. A variant added to a union therefore counts as new fields.
    """
    fields = set(schema.get("required", []))
    ref = schema.get("$ref")
    if ref is not None and ref not in seen:
        fields |= _required_fields(document, resolve_openapi_ref(document, ref), seen | {ref})
    for part in schema.get("allOf", []):
        fields |= _required_fields(document, part, seen)
    for keyword in ("anyOf", "oneOf"):
        for index, variant in enumerate(schema.get(keyword, [])):
            name = variant.get("$ref", "").rpartition("/")[2] or variant.get("title", index)
            fields |= {f"{name}.{field}" for field in _required_fields(document, variant, seen)}
    return fields


def _required_inputs(document: dict) -> dict[tuple[str, str], set[str]]:
    """Map each operation to its required parameters, JSON body and top-level body fields."""
    inputs = {}
    for path, item in document["paths"].items():
        for method in OPENAPI_METHODS & item.keys():
            operation = item[method]
            # An operation's parameter overrides its path item's parameter of the same name.
            parameters = {
                (parameter["in"], parameter["name"]): parameter.get("required", False)
                for raw in [*item.get("parameters", []), *operation.get("parameters", [])]
                for parameter in [_resolved(document, raw)]
            }
            required = {
                f"{location}.{name}"
                for (location, name), needed in parameters.items()
                if needed and location != "path"
            }
            body = _resolved(document, operation.get("requestBody", {}))
            if body.get("required"):
                required.add("body")
            schema = body.get("content", {}).get("application/json", {}).get("schema", {})
            required |= {f"body.{name}" for name in _required_fields(document, schema)}
            inputs[method, path] = required
    return inputs


def newly_required_inputs(before: dict, after: dict) -> dict[tuple[str, str], list[str]]:
    """Return the inputs that operations in both documents require only in ``after``."""
    old = _required_inputs(before)
    new = _required_inputs(after)
    return {
        key: sorted(new[key] - old[key])
        for key in sorted(old.keys() & new.keys())
        if new[key] - old[key]
    }


def _generation_value(source: str) -> str:
    values = [
        node.value
        for node in ast.parse(source).body
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Name) and target.id == "DATA_GENERATION"
    ]
    if len(values) != 1:
        raise ValueError(f"expected one DATA_GENERATION assignment, found {len(values)}")
    return ast.dump(values[0])


def _generation_change(before: str | None, after: str) -> str:
    if before is None:
        return "new file"
    return "" if _generation_value(before) == _generation_value(after) else "value changed"


def _openapi_requirement_change(before: str | None, after: str) -> str:
    if before is None:
        return ""
    required = newly_required_inputs(json.loads(before), json.loads(after))
    return "; ".join(
        f"{method.upper()} {path} requires {', '.join(names)}"
        for (method, path), names in required.items()
    )


CONTENT_SENSITIVE = {
    DATA_GENERATION: ("data generation", _generation_change),
    GOLDEN_OPENAPI: ("request inputs", _openapi_requirement_change),
}


def sensitive_reasons(paths: list[str], sides: DiffSides | None = None) -> list[str]:
    """Return why a diff must run its full lanes before merge, or an empty list.

    Without ``sides``, or when a side cannot be read or parsed, a content-sensitive file
    counts as changed.
    """
    reasons = {f"migrations: {path}" for path in paths if path.startswith(MIGRATIONS)}
    for path, (label, describe) in CONTENT_SENSITIVE.items():
        if path not in paths:
            continue
        if sides is None:
            reasons.add(f"{label}: {path} (no Git diff to compare)")
            continue
        try:
            change = describe(*sides(path))
        except (
            subprocess.CalledProcessError, OSError, SyntaxError, ValueError, LookupError,
            TypeError, AttributeError,
        ) as error:
            change = f"cannot compare: {error}"
        if change:
            reasons.add(f"{label}: {path} ({change})")
    return sorted(reasons)
