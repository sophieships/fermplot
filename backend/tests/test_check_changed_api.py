"""Tests for the changed-operation selection and the conformance case builder."""

import json
import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "ci_changed.py"
sys.path.insert(0, str(SCRIPT_PATH.parent))
import check_changed_api  # noqa: E402
import ci_changed  # noqa: E402

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]


@pytest.fixture
def build_changed_cases(tmp_path, monkeypatch):
    """Run the case builder's command in this process over the diff in ``tmp_path``."""

    def build():
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "argv", ["check_changed_api.py", "--base-ref", "main"])
        check_changed_api.main()

    return build


def test_operation_selection_follows_transitive_refs_and_keeps_methods_separate(tmp_path, git_repo):
    golden = tmp_path / ci_changed.GOLDEN_OPENAPI
    golden.parent.mkdir(parents=True)
    responses = {"200": {"description": "OK"}}
    document = {
        "openapi": "3.1.0",
        "info": {"title": "Example", "version": "1"},
        "components": {
            "schemas": {
                "Batch": {"$ref": "#/components/schemas/Item"},
                "Item": {"type": "string"},
                "Unused": {"type": "boolean"},
            },
        },
        "paths": {
            "/items": {
                "get": {"responses": responses},
                "put": {
                    "responses": responses,
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/Batch"}}
                        },
                    },
                },
            },
            "/obsolete": {"delete": {"responses": responses}},
        },
    }
    golden.write_text(json.dumps(document))
    git_repo("add", str(golden))
    git_repo("commit", "-qm", "base schema")
    base = git_repo("rev-parse", "HEAD")
    document["components"]["schemas"]["Item"]["pattern"] = "^item-"
    document["components"]["schemas"]["Unused"]["description"] = "Unused"
    post = {
        "responses": responses,
        "parameters": [{"name": "count", "in": "query", "schema": {"type": "integer"}}],
    }
    updated = {**document, "paths": {"/items": {**document["paths"]["/items"], "post": post}}}
    golden.write_text(json.dumps(updated))
    git_repo("add", str(golden))
    git_repo("commit", "-qm", "change schema")
    head = git_repo("rev-parse", "HEAD")
    golden.write_text("Uncommitted changes do not count in a GitHub event diff")

    env = dict(os.environ, EVENT_NAME="pull_request", PR_BASE_SHA=base, PR_HEAD_SHA=head)
    command = [sys.executable, str(SCRIPT_PATH), "--github", "--format"]
    operations = subprocess.check_output([*command, "operations"], cwd=tmp_path, env=env, text=True)
    outputs = subprocess.check_output([*command, "outputs"], cwd=tmp_path, env=env, text=True)

    assert operations.splitlines() == ["POST /items", "PUT /items"]
    assert "golden_openapi=true" in outputs.splitlines()
    result = subprocess.check_output(
        [sys.executable, str(SCRIPT_PATH.with_name("check_changed_api.py")), "--github"],
        cwd=tmp_path,
        env=env,
        text=True,
    )
    assert result.splitlines() == [
        "Building a valid case for POST /items",
        "Building an invalid case for POST /items",
        "Building a valid case for PUT /items",
        "Building an invalid case for PUT /items",
        "Built 2 valid and 2 invalid cases. Skipped 0 invalid cases.",
    ]


def test_the_case_builder_covers_the_whole_golden(tmp_path, git_repo, build_changed_cases, capsys):
    path = ci_changed.GOLDEN_OPENAPI
    source = (SCRIPT_PATH.parents[1] / path).read_text()
    document = json.loads(source)
    golden = tmp_path / path
    golden.parent.mkdir(parents=True)
    golden.write_text(json.dumps({**document, "paths": {}}))
    git_repo("add", str(golden))
    git_repo("commit", "-qm", "empty schema")
    golden.write_text(source)

    build_changed_cases()
    lines = capsys.readouterr().out.splitlines()

    operations = {
        f"{method.upper()} {route}"
        for route, item in document["paths"].items()
        for method in ci_changed.OPENAPI_METHODS & item.keys()
    }
    valid, invalid, skipped = set(), set(), set()
    for line in lines:
        if line.startswith("Building a valid case for "):
            valid.add(line.removeprefix("Building a valid case for "))
        elif line.startswith("Building an invalid case for "):
            invalid.add(line.removeprefix("Building an invalid case for "))
        elif line.startswith("Skipping invalid case for "):
            assert line.endswith(" (no negatable request inputs).")
            skipped.add(
                line.removeprefix("Skipping invalid case for ").removesuffix(
                    " (no negatable request inputs)."
                )
            )

    assert operations == valid == invalid | skipped
    assert invalid.isdisjoint(skipped)
    assert {"GET /health", "GET /api/runs/{run_id}", "DELETE /api/metrics/{code}"} <= skipped
    assert {"GET /api/experiments", "PUT /api/experiments/{experiment_id}/responses"} <= invalid
    assert lines[-1] == (
        f"Built {len(valid)} valid and {len(invalid)} invalid cases. "
        f"Skipped {len(skipped)} invalid cases."
    )


def test_the_case_builder_accepts_a_refused_description_change(
    tmp_path, git_repo, build_changed_cases, capsys
):
    path = ci_changed.GOLDEN_OPENAPI
    document = json.loads((SCRIPT_PATH.parents[1] / path).read_text())
    # Every operation can answer Refused; the whole-golden case builds them all.
    routes = ("/api/experiments", "/api/metrics/{code}", "/api/runs/{run_id}")
    document["paths"] = {route: document["paths"][route] for route in routes}
    golden = tmp_path / path
    golden.parent.mkdir(parents=True)
    golden.write_text(json.dumps(document))
    git_repo("add", str(golden))
    git_repo("commit", "-qm", "base schema")
    document["components"]["schemas"]["Refused"]["description"] = "The API refused the request."
    golden.write_text(json.dumps(document))

    build_changed_cases()

    output = capsys.readouterr().out
    assert "Building an invalid case for GET /api/experiments" in output
    assert (
        "Skipping invalid case for DELETE /api/metrics/{code} (no negatable request inputs)."
        in output
    )


@pytest.mark.parametrize("legacy", [False, True], ids=["fixed", "before-686"])
def test_the_case_builder_detects_the_response_batch_regression(
    tmp_path, git_repo, build_changed_cases, capsys, legacy
):
    path = ci_changed.GOLDEN_OPENAPI
    golden = tmp_path / path
    golden.parent.mkdir(parents=True)
    fixed = json.loads((SCRIPT_PATH.parents[1] / path).read_text())
    previous = deepcopy(fixed)
    batch = previous["components"]["schemas"]["ResponseBatch"]
    del batch["maxProperties"]
    batch["properties"] = {"responses": batch["properties"]["responses"]}
    batch["additionalProperties"] = False
    golden.write_text(json.dumps(fixed if legacy else previous))
    git_repo("add", str(golden))
    git_repo("commit", "-qm", "base schema")
    golden.write_text(json.dumps(previous if legacy else fixed))

    if legacy:
        with pytest.raises(Exception, match="does not support this schema"):
            build_changed_cases()
    else:
        build_changed_cases()

    lines = capsys.readouterr().out.splitlines()
    assert lines[:2] == [
        "Building a valid case for PUT /api/experiments/{experiment_id}/responses",
        "Building an invalid case for PUT /api/experiments/{experiment_id}/responses",
    ]
    if not legacy:
        assert lines[-1] == "Built 1 valid and 1 invalid cases. Skipped 0 invalid cases."
