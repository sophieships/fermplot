"""Tests for the operator statement compiler behind the performance baselines.

No database: the point of the helper is that it renders the product's own read
statements without one, and that what it renders carries placeholders instead of
identifiers and values.
"""

from __future__ import annotations

import os
import re

import pytest

from scripts.performance.compile_statements import (
    SHAPES,
    _parse_args,
    compile_shape,
    main,
    render_listing,
    render_script,
)

UUID_PATTERN = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
# A bare number. The lookarounds exclude the digits that belong to a bind name
# (`run_id_1_10`), to a decimal inside one, and to an issue reference such as
# `#613` in a provenance note, none of which is a bound value.
NUMERIC_LITERAL = re.compile(r"(?<![\w.$#'\"-])\d+(?:\.\d+)?(?![\w.])")
PLACEHOLDER = re.compile(r"%\(\w+\)s")


def _options(**overrides):
    argv = []
    for key, value in overrides.items():
        argv.extend([f"--{key.replace('_', '-')}", str(value)])
    return _parse_args(argv)


@pytest.mark.parametrize("shape", SHAPES)
def test_listing_carries_placeholders_and_no_values(shape):
    listing = render_listing(compile_shape(shape, _options()))

    assert PLACEHOLDER.search(listing) is not None
    assert UUID_PATTERN.search(listing) is None
    assert NUMERIC_LITERAL.findall(listing) == []


@pytest.mark.parametrize("shape", SHAPES)
def test_listing_names_its_request_and_its_identifier_binds(shape):
    statement = compile_shape(shape, _options())
    listing = render_listing(statement)

    assert statement.identifier_parameters
    assert statement.request in listing
    for source in statement.built_by:
        assert source in listing
    for name in statement.identifier_parameters:
        assert name in listing


@pytest.mark.parametrize("shape", ["dense-run", "comparison"])
def test_run_data_shapes_come_from_the_live_selector(shape):
    statement = compile_shape(shape, _options())

    # Only `_run_data_statement` names this CTE, so its presence is what proves the
    # printed SQL was built by the selector both endpoints call rather than by a
    # hand-maintained copy that can drift away from it.
    assert "filtered_measurements" in statement.sql
    assert "retained_plot_measurements" in statement.sql
    assert "%(workspace_id_1)s" in statement.sql


def test_run_id_placeholder_count_is_the_request_arity():
    dense = compile_shape("dense-run", _options())
    comparison = compile_shape("comparison", _options(run_count=12))

    assert [name for name in dense.identifier_parameters if name.startswith("run_id")] == [
        "run_id_1_1"
    ]
    assert [
        name for name in comparison.identifier_parameters if name.startswith("run_id")
    ] == [f"run_id_1_{index}" for index in range(1, 13)]


def test_run_list_shape_is_the_paginated_summary_query():
    statement = compile_shape("run-list", _options())

    assert "FROM runs" in statement.sql
    assert "LIMIT %(" in statement.sql and "OFFSET %(" in statement.sql
    assert "ORDER BY runs.created_at DESC NULLS LAST, runs.id DESC" in statement.sql


def test_raw_job_read_shape_is_the_ingestion_read():
    statement = compile_shape("raw-job-read", _options())

    assert "FROM measurements_raw" in statement.sql
    assert statement.identifier_parameters == ("job_id_1",)


def test_compiling_restores_the_ambient_enforcement_setting(monkeypatch):
    monkeypatch.delenv("WORKSPACE_ENFORCEMENT_ENABLED", raising=False)

    compile_shape("dense-run", _options())

    assert "WORKSPACE_ENFORCEMENT_ENABLED" not in os.environ

    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "false")

    compile_shape("dense-run", _options())

    assert os.environ["WORKSPACE_ENFORCEMENT_ENABLED"] == "false"


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("wrap", ["explain", "copy"])
def test_script_prompts_for_identifiers_and_never_prints_one(shape, wrap):
    statement = compile_shape(shape, _options())

    script = render_script(statement, wrap=wrap)

    assert UUID_PATTERN.search(script) is None
    assert PLACEHOLDER.search(script) is None
    for name in statement.identifier_parameters:
        assert f"' {name}" in script
        assert f":'{name}'" in script
    for name in statement.value_parameters:
        assert f"\\set {name} " in script


def test_explain_script_captures_a_first_and_a_repeat_execution():
    script = render_script(compile_shape("raw-job-read", _options()), wrap="explain")

    assert script.count("EXPLAIN (ANALYZE, BUFFERS, WAL, SETTINGS, FORMAT JSON)") == 2


def test_copy_script_streams_the_selection_to_stdout():
    script = render_script(compile_shape("dense-run", _options()), wrap="copy")

    assert script.startswith("-- dense-run:")
    assert "COPY (" in script and ") TO STDOUT;" in script


def test_main_prints_every_shape_by_default(capsys):
    assert main([]) == 0

    printed = capsys.readouterr().out
    for shape in SHAPES:
        assert f"-- shape:   {shape}" in printed
    assert UUID_PATTERN.search(printed) is None
    assert NUMERIC_LITERAL.findall(printed) == []


def test_script_mode_requires_one_shape():
    with pytest.raises(SystemExit):
        _parse_args(["--script", "explain"])
