"""Integer validation on all registered JSON request bodies."""

from typing import cast

import pytest
from fastapi.params import Form
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import TypeAdapter, ValidationError
from pydantic_core import CoreSchema, SchemaValidator

from app.main import app
from app.schemas.common import JsonInteger

pytestmark = pytest.mark.core


def _int_nodes(schema):
    if isinstance(schema, dict):
        return (schema.get("type") == "int") + sum(_int_nodes(value) for value in schema.values())
    if isinstance(schema, list | tuple):
        return sum(_int_nodes(value) for value in schema)
    return 0


def _integer_branches(schema, field, config, wrappers=()):
    kind = schema["type"]
    if kind == "int":
        # Bounds could reject both true and 1 after coercion. Probe the integer parser
        # and its validators independently of those bounds.
        branch = {key: value for key, value in schema.items() if key in {"type", "strict"}}
        for wrapper in reversed(wrappers):
            branch = {**wrapper, "schema": branch}
        yield field, SchemaValidator(cast(CoreSchema, branch), config)
    elif kind == "model":
        yield from _integer_branches(schema["schema"], schema["cls"].__name__, schema["config"])
    elif kind in {"model-fields", "typed-dict"}:
        for name, child in schema["fields"].items():
            yield from _integer_branches(child["schema"], f"{field}.{name}", config)
    elif kind in {"union", "tagged-union"}:
        choices = schema["choices"]
        for choice in choices.values() if kind == "tagged-union" else choices:
            yield from _integer_branches(
                choice[0] if isinstance(choice, tuple) else choice, field, config
            )
    elif kind == "definitions":
        for child in [schema["schema"], *schema["definitions"]]:
            yield from _integer_branches(child, field, config)
    elif kind in {"list", "set", "frozenset", "tuple"}:
        items = schema.get("items_schema", [])
        for item in items if isinstance(items, list) else [items]:
            yield from _integer_branches(item, f"{field}[]", config)
    elif kind == "dict":
        if "values_schema" in schema:
            yield from _integer_branches(schema["values_schema"], f"{field}[]", config)
    elif kind == "json-or-python":
        yield from _integer_branches(schema["python_schema"], field, config, wrappers)
    elif kind == "missing-sentinel" and "schema" in schema:
        yield from _integer_branches(schema["schema"], field, config, (*wrappers, schema))
    elif kind in {"function-before", "function-after", "function-wrap", "default", "nullable"}:
        if schema.get("json_schema_input_schema", {}).get("type") == "str":
            for _ in range(_int_nodes(schema["schema"])):
                yield field, None
            return
        if kind.startswith("function-"):
            wrappers = (*wrappers, schema)
        yield from _integer_branches(schema["schema"], field, config, wrappers)


def test_json_request_integer_branches_refuse_booleans():
    failures = set()
    checked = set()
    for route in iter_route_contexts(app.routes):
        if not isinstance(route.original_route, APIRoute):
            continue
        body = route.body_field
        if body is None or isinstance(body.field_info, Form):
            continue
        media_type = body.field_info.media_type
        if media_type != "application/json" and not media_type.endswith("+json"):
            continue
        schema = body._type_adapter.core_schema
        branches = list(_integer_branches(schema, body.name, {}))
        # A schema kind the walk does not know would otherwise drop its fields unseen.
        assert len(branches) == _int_nodes(schema), body.name
        for field, validator in branches:
            if validator is None:
                continue
            checked.add(field)
            value = validator.validate_python(1)
            assert type(value) is int and value == 1, field
            for boolean in (True, False):
                try:
                    validator.validate_python(boolean)
                except ValidationError:
                    continue
                failures.add(field)

    assert checked
    assert not failures, f"Integer fields accepting booleans: {', '.join(sorted(failures))}"


def test_json_integer_preserves_whole_number_parsing():
    adapter = TypeAdapter(JsonInteger)
    for raw in ("1", "1.0"):
        value = adapter.validate_json(raw)
        assert type(value) is int and value == 1
    with pytest.raises(ValidationError, match="int_from_float"):
        adapter.validate_json("1.5")
