"""The offline verifier reads each released bundle format and refuses a mix of two."""

from __future__ import annotations

import csv
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from app.portable.fermplot import bundle
from app.portable.fermplot.workspace_bundle import verify_workspace_bundle
from app.portable.fermplot.workspace_bundle_models import ASSAYS_HEADER
from tests.test_workspace_bundle_verifier import (
    NOW,
    _csv_bytes,
    _write_complete_outputs_bundle,
    _write_valid_bundle,
)

MANIFEST_SCHEMA = "schemas/manifest.schema.json"
# The manifest schema and an assay table as the last v1 release wrote them.
V1_FIXTURES = Path(__file__).parent / "fixtures/workspace_bundle_v1"
V1_ASSAYS = (V1_FIXTURES / "assays.csv").read_bytes()
V1_VERSIONS = {"bundle_format_version": 1, "run_bundle_format_version": 4}


def _v1_manifest_schema() -> tuple[str, dict[str, Any]]:
    return MANIFEST_SCHEMA, json.loads((V1_FIXTURES / "manifest.schema.json").read_text())


def _assays_csv(value_json: str) -> bytes:
    row = tuple(value_json if column == "value_json" else "" for column in ASSAYS_HEADER)
    return _csv_bytes(ASSAYS_HEADER, [row])


def test_v1_bundle_with_v4_runs_still_verifies(tmp_path):
    bundle_path = _write_valid_bundle(
        tmp_path / "v1.zip",
        override_schema=_v1_manifest_schema(),
        manifest_overrides=V1_VERSIONS,
        assays_bytes=V1_ASSAYS,
    )

    report = verify_workspace_bundle(bundle_path)

    assert report.errors == []
    assert (report.bundle_format_version, report.run_bundle_format_version) == (1, 4)


def test_v1_bundle_with_saved_outputs_still_verifies(tmp_path):
    def write_v1_members(files: dict[str, bytes], _ids: dict[str, Any]) -> None:
        name, schema = _v1_manifest_schema()
        files[name] = json.dumps(schema).encode()
        for member in files:
            if member.endswith("/assays.csv"):
                files[member] = V1_ASSAYS

    bundle_path = _write_complete_outputs_bundle(
        tmp_path / "v1.zip", mutate_files=write_v1_members, manifest_overrides=V1_VERSIONS
    )

    assert verify_workspace_bundle(bundle_path).errors == []


@pytest.mark.parametrize(
    ("versions", "schema", "assays", "error"),
    [
        ({}, None, V1_ASSAYS, "assays.csv: CSV header mismatch"),
        (
            V1_VERSIONS,
            _v1_manifest_schema(),
            _csv_bytes(ASSAYS_HEADER, []),
            "assays.csv: CSV header mismatch",
        ),
        (V1_VERSIONS, None, V1_ASSAYS, "embedded schema does not match"),
        ({}, _v1_manifest_schema(), None, "embedded schema does not match"),
        ({"run_bundle_format_version": 4}, None, V1_ASSAYS, "invalid manifest.json"),
        ({"bundle_format_version": 1}, _v1_manifest_schema(), None, "invalid manifest.json"),
    ],
)
def test_bundle_mixing_two_format_versions_fails(tmp_path, versions, schema, assays, error):
    bundle_path = _write_valid_bundle(
        tmp_path / "mixed.zip",
        override_schema=schema,
        manifest_overrides=versions,
        assays_bytes=assays,
    )

    report = verify_workspace_bundle(bundle_path)

    assert report.ok is False
    assert len(report.errors) == 1 and error in report.errors[0]


@pytest.mark.parametrize("value_json", ["", "{}", "[]", '{"a": [1.5, null], "b": "\\u00b5"}'])
def test_canonical_structured_assay_value_passes(tmp_path, value_json):
    bundle_path = _write_valid_bundle(
        tmp_path / "structured.zip", assays_bytes=_assays_csv(value_json)
    )

    assert verify_workspace_bundle(bundle_path).errors == []


@pytest.mark.parametrize(
    "value_json",
    [
        "trace",
        '"trace"',
        "4.2",
        "null",
        '{"b": 1, "a": 2}',
        '{"a":1}',
        '{"a": 1, "a": 2}',
        '{"a": "µ"}',
        "[NaN]",
        "[1e999]",
    ],
)
def test_noncanonical_or_scalar_assay_json_fails(tmp_path, value_json):
    bundle_path = _write_valid_bundle(tmp_path / "bad.zip", assays_bytes=_assays_csv(value_json))

    report = verify_workspace_bundle(bundle_path)

    assert len(report.errors) == 1
    assert "assays.csv:2: value_json must be a canonical JSON object or array" in report.errors[0]


def test_assay_row_without_every_column_fails(tmp_path):
    short_row = _csv_bytes(ASSAYS_HEADER, [("S-1",)])
    bundle_path = _write_valid_bundle(tmp_path / "short.zip", assays_bytes=short_row)

    report = verify_workspace_bundle(bundle_path)

    assert len(report.errors) == 1 and "assays.csv:2: expected" in report.errors[0]


def _run_bundle(path: Path, version: int, assays: bytes) -> Path:
    manifest = {
        "bundle_format_version": version,
        "selection": {"resolution": "full"},
        "components": {"assays": {"included": True}},
        "run": {"id": "run-1"},
        "data_revision": "1",
        "generated_at": NOW.isoformat(),
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("assays.csv", assays)
    return path


V4_ROW = V1_ASSAYS + b"S-1" + b"," * V1_ASSAYS.count(b",") + b"\r\n"


@pytest.mark.parametrize(
    ("version", "assays"),
    [(4, V4_ROW), (5, _assays_csv("")), (5, _assays_csv('{"a": [1.5, null]}'))],
)
def test_run_reader_yields_the_same_columns_from_each_format(tmp_path, version, assays):
    (row,) = bundle.readings(_run_bundle(tmp_path / "run.zip", version, assays), "assays")

    assert (row["run_id"], row["value"], row["advisory"]) == ("run-1", "", "")
    assert "value_json" not in row


@pytest.mark.parametrize(
    ("version", "assays", "error"),
    [
        (5, V4_ROW, "assays.csv: CSV header mismatch"),
        (4, _assays_csv(""), "assays.csv: CSV header mismatch"),
        *(
            (5, _assays_csv(cell), "assays.csv:2: value_json must be a canonical JSON")
            for cell in ("[NaN]", '{"a":1}', "trace")
        ),
    ],
)
def test_run_reader_refuses_assays_that_break_the_format(tmp_path, version, assays, error):
    path = _run_bundle(tmp_path / "run.zip", version, assays)

    with pytest.raises(ValueError, match=error):
        list(bundle.readings(path, "assays"))


def test_reading_a_large_structured_value_leaves_the_csv_field_limit_alone(tmp_path):
    trace = json.dumps([index / 7 for index in range(10_000)])
    limit = csv.field_size_limit()
    assert len(trace) > limit
    path = _run_bundle(tmp_path / "run.zip", 5, _assays_csv(trace))

    for _row in bundle.readings(path, "assays"):
        assert csv.field_size_limit() == limit
    assert csv.field_size_limit() == limit


def test_concurrent_reads_of_large_structured_values_keep_the_csv_field_limit(tmp_path):
    trace = json.dumps([index / 7 for index in range(10_000)])
    limit = csv.field_size_limit()
    row = tuple(trace if column == "value_json" else "" for column in ASSAYS_HEADER)
    path = _run_bundle(tmp_path / "run.zip", 5, _csv_bytes(ASSAYS_HEADER, [row] * 10))

    try:
        with ThreadPoolExecutor(4) as pool:
            reads = [
                pool.submit(lambda: len(list(bundle.readings(path, "assays")))) for _ in range(8)
            ]
        assert [read.result() for read in reads] == [10] * 8
        assert csv.field_size_limit() == limit
    finally:
        csv.field_size_limit(limit)
