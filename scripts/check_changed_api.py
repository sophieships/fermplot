"""Build valid and invalid Schemathesis cases for the operations changed by a diff."""

import argparse

import schemathesis
from ci_changed import changed_openapi_operations, resolve_openapi_ref
from hypothesis import Phase, find, settings
from schemathesis.core import NOT_SET
from schemathesis.generation import GenerationMode
from schemathesis.generation.meta import ParameterLocation

CASE_SETTINGS = settings(derandomize=True, phases=(Phase.generate,), deadline=None)


def _negated_batch_body(document: dict, method: str, path: str) -> dict | None:
    operation = document["paths"][path][method]
    request = operation.get("requestBody", {})
    content = request.get("content", {})
    media = content.get("application/json", {})
    body = media.get("schema", {})
    if not isinstance(body, dict):
        return None
    if "$ref" in body:
        if len(body) != 1:
            return None
        body = resolve_openapi_ref(document, body["$ref"])
    if not isinstance(body, dict):
        return None
    properties = body.get("properties", {})
    if (
        body.get("type") != "object"
        or len(properties) != 1
        or list(properties) != body.get("required")
        or "not" in body
        or "patternProperties" in body
    ):
        return None
    items = next(iter(properties.values()))
    if not isinstance(items, dict) or items.get("type") != "array":
        return None
    if body.get("additionalProperties") is False:
        keywords = ("required", "additionalProperties", "properties")
    elif body.get("maxProperties") == 1:
        keywords = ("required", "maxProperties")
    else:
        return None

    # Negate these constraints together so an easier mutation cannot hide #686's failure.
    negated = {key: value for key, value in body.items() if key not in keywords}
    negated["not"] = {key: body[key] for key in keywords}
    item = document["paths"][path]
    modified = {
        **operation,
        "requestBody": {
            **request,
            "content": {"application/json": {**media, "schema": negated}},
        },
    }
    return {**document, "paths": {**document["paths"], path: {**item, method: modified}}}


def build_cases(document: dict, operations: list[tuple[str, str]]) -> None:
    """Build one case of each kind per operation without using an HTTP transport."""
    if not operations:
        print("No changed OpenAPI operations.")
        return
    schema = schemathesis.openapi.from_dict(document)
    for method, path in operations:
        operation = schema[path][method]
        label = f"{method.upper()} {path}"
        print(f"Building a valid case for {label}", flush=True)
        find(operation.as_strategy(), lambda _: True, settings=CASE_SETTINGS)

        print(f"Building an invalid case for {label}", flush=True)
        negated = _negated_batch_body(document, method, path)
        if negated is not None:
            inverted = schemathesis.openapi.from_dict(negated)[path][method]
            find(
                inverted.as_strategy(),
                lambda case: case.body is not NOT_SET,
                settings=CASE_SETTINGS,
            )
        else:
            negate_body = any(body.is_negatable for body in operation.body)
            find(
                operation.as_strategy(GenerationMode.NEGATIVE),
                lambda case, negate_body=negate_body: (
                    case.meta is not None
                    and case.meta.generation.mode.is_negative
                    and (not negate_body or case.meta.is_negative_at(ParameterLocation.BODY))
                ),
                settings=CASE_SETTINGS,
            )
    print(f"Built valid and invalid cases for {len(operations)} changed OpenAPI operations.")


def main() -> None:
    """Run the build-only OpenAPI check for a local or pull-request diff."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument("--github", action="store_true")
    args = parser.parse_args()
    build_cases(*changed_openapi_operations(args.base_ref, github=args.github))


if __name__ == "__main__":
    main()
