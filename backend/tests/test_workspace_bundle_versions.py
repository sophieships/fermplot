"""The offline verifier reads each released bundle format and refuses a mix of two."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.portable.fermplot.workspace_bundle import verify_workspace_bundle
from app.portable.fermplot.workspace_bundle_models import ASSAYS_HEADER
from tests.test_workspace_bundle_verifier import _csv_bytes, _write_valid_bundle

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
