"""Tests for the diffs that must run their full lanes before merge (scripts/ci_sensitive.py)."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import ci_changed
import ci_sensitive

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

GENERATION_FILE = '"""Stored data shape."""\n\nDATA_GENERATION = 4\n'


@pytest.mark.parametrize("github", [True, False], ids=["event-diff", "worktree"])
@pytest.mark.parametrize(
    ("source", "sensitive"),
    [
        ('"""Reworded."""\n\nDATA_GENERATION = 4\n', False),
        ('"""Stored data shape."""\n\nDATA_GENERATION: int = 4  # unchanged\n', False),
        (GENERATION_FILE.replace("4", "5"), True),
        ("DATA_GENERATION =\n", True),
        ("GENERATION = 4\n", True),
        (None, True),
    ],
    ids=["docstring", "annotation", "bump", "unparsable", "renamed-constant", "deleted"],
)
def test_only_a_changed_data_generation_value_takes_the_full_lanes(
    tmp_path, git_repo, monkeypatch, github, source, sensitive
):
    path = tmp_path / ci_sensitive.DATA_GENERATION
    path.parent.mkdir(parents=True)
    path.write_text(GENERATION_FILE)
    git_repo("add", ".")
    git_repo("commit", "-qm", "generation")
    base = git_repo("rev-parse", "HEAD")
    git_repo("checkout", "-qb", "feature")
    if source is None:
        path.unlink()
    else:
        path.write_text(source)
    if github:
        git_repo("commit", "-qam", "change")
        monkeypatch.setenv("PR_BASE_SHA", base)
        monkeypatch.setenv("PR_HEAD_SHA", git_repo("rev-parse", "HEAD"))
    monkeypatch.chdir(tmp_path)

    reasons = ci_sensitive.sensitive_reasons(
        [ci_sensitive.DATA_GENERATION],
        lambda name: ci_changed.diff_sides(name, "main", github=github),
    )

    assert bool(reasons) == sensitive


@pytest.mark.parametrize("path", [ci_sensitive.DATA_GENERATION, ci_changed.GOLDEN_OPENAPI])
def test_a_content_sensitive_file_without_a_readable_base_takes_the_full_lanes(
    tmp_path, git_repo, monkeypatch, path
):
    monkeypatch.chdir(tmp_path)

    assert ci_sensitive.sensitive_reasons([path])
    assert ci_sensitive.sensitive_reasons(
        [path], lambda name: ci_changed.diff_sides(name, "missing-ref", github=False)
    )


def _parameter(name, *, required, location="query"):
    return {"name": name, "in": location, "required": required}


def _json_body(schema, *, required=True):
    return {
        "requestBody": {"required": required, "content": {"application/json": {"schema": schema}}}
    }


def _document(operation, *, path_parameters=(), **schemas):
    return {
        "paths": {"/runs/{run_id}": {"parameters": list(path_parameters), "patch": operation}},
        "components": {"schemas": schemas},
    }


REASON = {"$ref": "#/components/schemas/Edit"}
OPTIONAL_EDIT = {"properties": {"note": {}, "reason": {}}, "required": ["note"]}
REQUIRED_EDIT = {**OPTIONAL_EDIT, "required": ["note", "reason"]}
OTHER = {"$ref": "#/components/schemas/Other"}


def _tree(edit):
    children = {"type": "array", "items": REASON}
    return {**edit, "properties": {**edit["properties"], "children": children}}


@pytest.mark.parametrize(
    ("before", "after", "added"),
    [
        pytest.param(
            _document({}),
            _document({"parameters": [_parameter("reason", required=True)]}),
            ["query.reason"],
            id="new-query",
        ),
        pytest.param(
            _document({"parameters": [_parameter("X-Key", required=False, location="header")]}),
            _document({"parameters": [_parameter("X-Key", required=True, location="header")]}),
            ["header.X-Key"],
            id="header-becomes-required",
        ),
        pytest.param(
            _document({}),
            _document({}, path_parameters=[_parameter("reason", required=True)]),
            ["query.reason"],
            id="path-item-query",
        ),
        pytest.param(
            _document({}),
            _document(
                {"parameters": [_parameter("reason", required=False)]},
                path_parameters=[_parameter("reason", required=True)],
            ),
            [],
            id="operation-overrides-path-item",
        ),
        pytest.param(
            _document({}),
            _document(
                {
                    "parameters": [
                        _parameter("reason", required=False),
                        _parameter("run_id", required=True, location="path"),
                    ]
                }
            ),
            [],
            id="optional-query-and-path",
        ),
        pytest.param(
            _document(_json_body(REASON, required=False), Edit=OPTIONAL_EDIT),
            _document(_json_body(REASON), Edit=OPTIONAL_EDIT),
            ["body"],
            id="body-becomes-required",
        ),
        pytest.param(
            _document(_json_body(REASON), Edit=OPTIONAL_EDIT),
            _document(_json_body(REASON), Edit=REQUIRED_EDIT),
            ["body.reason"],
            id="referenced-field",
        ),
        pytest.param(
            _document(
                _json_body({"anyOf": [REASON, {"type": "null"}]}, required=False),
                Edit=OPTIONAL_EDIT,
            ),
            _document(
                _json_body({"anyOf": [REASON, {"type": "null"}]}, required=False),
                Edit=REQUIRED_EDIT,
            ),
            ["body.reason"],
            id="field-of-an-optional-body",
        ),
        pytest.param(
            _document(_json_body(REASON), Edit=OPTIONAL_EDIT),
            _document(_json_body({**REASON, "required": ["reason"]}), Edit=OPTIONAL_EDIT),
            ["body.reason"],
            id="required-beside-a-reference",
        ),
        pytest.param(
            _document(_json_body({"allOf": [REASON]}), Edit=OPTIONAL_EDIT),
            _document(
                _json_body({"allOf": [REASON, {"required": ["reason"]}]}), Edit=OPTIONAL_EDIT
            ),
            ["body.reason"],
            id="all-of-part",
        ),
        pytest.param(
            _document(_json_body(REASON), Edit={**OPTIONAL_EDIT, "allOf": [REASON]}),
            _document(_json_body(REASON), Edit={**REQUIRED_EDIT, "allOf": [REASON]}),
            ["body.reason"],
            id="recursive-schema",
        ),
        pytest.param(
            _document(_json_body(REASON), Edit=REQUIRED_EDIT),
            _document(_json_body(REASON), Edit=OPTIONAL_EDIT),
            [],
            id="field-becomes-optional",
        ),
        pytest.param(
            _document(_json_body({"properties": {"edit": {**REASON}}}), Edit=OPTIONAL_EDIT),
            _document(
                _json_body({"properties": {"edit": {**REASON, "required": ["reason"]}}}),
                Edit=OPTIONAL_EDIT,
            ),
            ["body.edit.reason"],
            id="required-beside-a-nested-reference",
        ),
        pytest.param(
            _document(_json_body({"type": "array", "items": REASON}), Edit=OPTIONAL_EDIT),
            _document(_json_body({"type": "array", "items": REASON}), Edit=REQUIRED_EDIT),
            ["body[].reason"],
            id="array-body",
        ),
        pytest.param(
            _document(
                _json_body({"properties": {"edit": {"anyOf": [REASON, OTHER]}}}),
                Edit=OPTIONAL_EDIT,
                Other=REQUIRED_EDIT,
            ),
            _document(
                _json_body({"properties": {"edit": {"anyOf": [REASON, OTHER]}}}),
                Edit=REQUIRED_EDIT,
                Other=REQUIRED_EDIT,
            ),
            ["body.edit.Edit.reason"],
            id="nested-union-variant",
        ),
        pytest.param(
            _document(_json_body(REASON), Edit=_tree(OPTIONAL_EDIT)),
            _document(_json_body(REASON), Edit=_tree(REQUIRED_EDIT)),
            ["body.reason"],
            id="recursive-children",
        ),
        pytest.param(
            _document(_json_body({"properties": {}})),
            _document(_json_body({"properties": {"edit": REASON}}), Edit=REQUIRED_EDIT),
            [],
            id="new-optional-object",
        ),
        pytest.param(
            _document(_json_body({"properties": {}})),
            _document(
                _json_body({"properties": {"edit": REASON}, "required": ["edit"]}),
                Edit=REQUIRED_EDIT,
            ),
            ["body.edit"],
            id="new-required-object",
        ),
    ],
)
def test_newly_required_request_inputs_of_an_existing_operation_are_found(before, after, added):
    golden = ci_changed.GOLDEN_OPENAPI
    changes = ci_sensitive.newly_required_inputs(before, after)

    assert changes == ({("patch", "/runs/{run_id}"): added} if added else {})
    assert bool(
        ci_sensitive.sensitive_reasons([golden], lambda _: (json.dumps(before), json.dumps(after)))
    ) == bool(added)


@pytest.mark.parametrize(
    ("schema", "field", "operations"),
    [
        (
            "CompleteExperiment",
            "reason",
            [("post", "/api/experiments/{experiment_id}/transitions")],
        ),
        (
            "ResponsesQuery-Input",
            "run_ids",
            [("post", "/api/scientific-queries"), ("post", "/api/scientific-queries/estimate")],
        ),
    ],
)
def test_a_field_newly_required_by_one_union_variant_takes_the_full_lanes(
    schema, field, operations
):
    golden = ci_changed.GOLDEN_OPENAPI
    before = (ci_changed.REPO_ROOT / golden).read_text()
    after = json.loads(before)
    variant = after["components"]["schemas"][schema]
    assert field in variant["properties"]
    assert field not in variant["required"]
    variant["required"].append(field)

    changes = ci_sensitive.newly_required_inputs(json.loads(before), after)

    assert changes == {operation: [f"body.{schema}.{field}"] for operation in operations}
    assert ci_sensitive.sensitive_reasons([golden], lambda _: (before, json.dumps(after)))


@pytest.mark.parametrize(
    ("schema", "field", "changes"),
    [
        (
            "AnalysisPlanV1",
            "constrain_candidates",
            {
                ("put", "/api/experiments/{experiment_id}/analysis-plan"): [
                    "body.document.constrain_candidates"
                ]
            },
        ),
        (
            "UnitUpsert",
            "block_label",
            {
                ("post", "/api/experiments/{experiment_id}/analysis-plan/control-preview"): [
                    "body.UnitBatch.units[].UnitUpsert.block_label"
                ],
                ("put", "/api/experiments/{experiment_id}/design-units"): [
                    "body.units[].UnitUpsert.block_label"
                ],
            },
        ),
        (
            "Body_upload_file_api_upload_post",
            "file_kind",
            {("post", "/api/upload"): ["body.file_kind"]},
        ),
        (
            "AmbrUploadOptions",
            "interval",
            {("post", "/api/upload"): ["body.ambr_options.interval"]},
        ),
    ],
    ids=["nested-object", "array-item", "multipart-field", "json-in-a-multipart-part"],
)
def test_a_newly_required_nested_or_multipart_field_takes_the_full_lanes(schema, field, changes):
    golden = ci_changed.GOLDEN_OPENAPI
    before = (ci_changed.REPO_ROOT / golden).read_text()
    after = json.loads(before)
    target = after["components"]["schemas"][schema]
    assert field in target["properties"]
    assert field not in target.get("required", [])
    target["required"] = [*target.get("required", []), field]

    assert ci_sensitive.newly_required_inputs(json.loads(before), after) == changes
    assert ci_sensitive.sensitive_reasons([golden], lambda _: (before, json.dumps(after)))


@pytest.mark.parametrize("keyword", ["anyOf", "oneOf"])
def test_a_property_that_becomes_optional_and_nullable_requires_nothing_new(keyword):
    before = json.loads((ci_changed.REPO_ROOT / ci_changed.GOLDEN_OPENAPI).read_text())
    after = json.loads(json.dumps(before))
    revise = after["components"]["schemas"]["AnalysisPlanRevise"]
    plan = revise["properties"]["document"]
    assert plan["$ref"].endswith("/AnalysisPlanV1")
    assert after["components"]["schemas"]["AnalysisPlanV1"]["required"]
    revise["properties"]["document"] = {keyword: [plan, {"type": "null"}]}
    revise["required"].remove("document")

    assert ci_sensitive.newly_required_inputs(before, after) == {}


def test_new_operations_and_a_new_golden_stay_bounded():
    after = _document({"parameters": [_parameter("reason", required=True)]})
    before = json.dumps({"paths": {}})

    for base in (before, None):
        assert not ci_sensitive.sensitive_reasons(
            [ci_changed.GOLDEN_OPENAPI], lambda _, base=base: (base, json.dumps(after))
        )
