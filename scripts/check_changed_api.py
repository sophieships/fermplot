"""Build valid and invalid Schemathesis cases for the operations changed by a diff."""

import argparse

import schemathesis
from ci_changed import changed_openapi_operations, resolve_openapi_ref
from hypothesis import Phase, find, settings
from schemathesis.core import NOT_SET
from schemathesis.generation import GenerationMode
from schemathesis.generation.meta import ParameterLocation
from schemathesis.schemas import APIOperation
from schemathesis.specs.openapi._hypothesis import can_negate_headers, can_negate_path_parameters

CASE_SETTINGS = settings(derandomize=True, phases=(Phase.generate,), deadline=None)


def _has_negatable_parameters(operation: APIOperation) -> bool:
    if operation.query or (operation.path_parameters and can_negate_path_parameters(operation)):
        return True
    return any(
        operation.get_parameter_set(location) and can_negate_headers(operation, location)
        for location in (ParameterLocation.HEADER, ParameterLocation.COOKIE)
    )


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
    """Build valid cases and any applicable invalid cases without using an HTTP transport."""
    if not operations:
        print("No changed OpenAPI operations.")
        return
    schema = schemathesis.openapi.from_dict(document)
    invalid_cases = 0
    for method, path in operations:
        operation = schema[path][method]
        label = f"{method.upper()} {path}"
        print(f"Building a valid case for {label}", flush=True)
        find(operation.as_strategy(), lambda _: True, settings=CASE_SETTINGS)

        negated = _negated_batch_body(document, method, path)
        negate_body = negated is None and any(body.is_negatable for body in operation.body)
        if negated is None and not (negate_body or _has_negatable_parameters(operation)):
            print(f"Skipping invalid case for {label} (no negatable request inputs).", flush=True)
            continue

        print(f"Building an invalid case for {label}", flush=True)
        if negated is not None:
            inverted = schemathesis.openapi.from_dict(negated)[path][method]
            find(
                inverted.as_strategy(),
                lambda case: case.body is not NOT_SET,
                settings=CASE_SETTINGS,
            )
        else:
            find(
                operation.as_strategy(GenerationMode.NEGATIVE),
                lambda case, negate_body=negate_body: (
                    case.meta is not None
                    and case.meta.generation.mode.is_negative
                    and (not negate_body or case.meta.is_negative_at(ParameterLocation.BODY))
                ),
                settings=CASE_SETTINGS,
            )
        invalid_cases += 1
    print(
        f"Built {len(operations)} valid and {invalid_cases} invalid cases. "
        f"Skipped {len(operations) - invalid_cases} invalid cases."
    )


def main() -> None:
    """Run the build-only OpenAPI check for a local or pull-request diff."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument("--github", action="store_true")
    args = parser.parse_args()
    build_cases(*changed_openapi_operations(args.base_ref, github=args.github))


if __name__ == "__main__":
    main()
