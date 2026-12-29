"""Decide which diffs must run their full lanes before merge."""

from __future__ import annotations

import ast
import json
import subprocess
from collections.abc import Callable
from typing import NamedTuple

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


class _Fields(NamedTuple):
    """Input paths: the required ones, each with the property that holds it, and every one."""

    required: dict[str, str]
    known: set[str]


def _collect_fields(
    document: dict, schema: dict, fields: _Fields, prefix: str, owner: str = "",
    seen: frozenset[str] = frozenset(),
) -> None:
    """Add a schema's fields at any depth, those of a union's variant prefixed with its name.

    The prefix keeps a field that one variant already requires from hiding the same field
    newly required by another. A variant added to a union therefore counts as new fields.
    A nullable schema is no union, so its fields keep the names they have without the null.
    """
    for name in schema.get("required", []):
        fields.required[prefix + name] = owner
        fields.known.add(prefix + name)
    ref = schema.get("$ref")
    if ref is not None and ref not in seen:
        target = resolve_openapi_ref(document, ref)
        _collect_fields(document, target, fields, prefix, owner, seen | {ref})
    # A multipart part can hold a JSON document, which contentSchema describes.
    content = [schema["contentSchema"]] if "contentSchema" in schema else []
    for part in [*schema.get("allOf", []), *content]:
        _collect_fields(document, part, fields, prefix, owner, seen)
    for keyword in ("anyOf", "oneOf"):
        variants = schema.get(keyword, [])
        present = [variant for variant in variants if variant.get("type") != "null"]
        if len(present) == 1 < len(variants):
            _collect_fields(document, present[0], fields, prefix, owner, seen)
            continue
        for index, variant in enumerate(variants):
            name = variant.get("$ref", "").rpartition("/")[2] or variant.get("title", index)
            _collect_fields(document, variant, fields, f"{prefix}{name}.", owner, seen)
    if items := schema.get("items"):
        _collect_fields(document, items, fields, f"{prefix.removesuffix('.')}[].", owner, seen)
    for name, value in schema.get("properties", {}).items():
        path = prefix + name
        fields.known.add(path)
        _collect_fields(document, value, fields, f"{path}.", path, seen)


def _request_fields(document: dict) -> dict[tuple[str, str], _Fields]:
    """Map each operation to its parameters, body and body fields."""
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
            fields = _Fields(
                {
                    f"{location}.{name}": ""
                    for (location, name), needed in parameters.items()
                    if needed and location != "path"
                },
                {""},
            )
            body = _resolved(document, operation.get("requestBody", {}))
            if body.get("required"):
                fields.required["body"] = ""
            for media_type in ("application/json", "multipart/form-data"):
                schema = body.get("content", {}).get(media_type, {}).get("schema", {})
                _collect_fields(document, schema, fields, "body.")
            inputs[method, path] = fields
    return inputs


def newly_required_inputs(before: dict, after: dict) -> dict[tuple[str, str], list[str]]:
    """Return the inputs that operations in both documents require only in ``after``.

    A field inside a property that is itself new does not count: no existing request sends it.
    """
    old = _request_fields(before)
    new = _request_fields(after)
    changes = {}
    for key in sorted(old.keys() & new.keys()):
        added = sorted(
            path for path, owner in new[key].required.items()
            if path not in old[key].required and owner in old[key].known
        )
        if added:
            changes[key] = added
    return changes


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
