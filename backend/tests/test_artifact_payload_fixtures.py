"""The shared payload fixtures the frontend validates against the same closed schemas."""

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from app.schemas.artifacts import ArtifactPayload
from app.services.artifact_canonical import CanonicalizationError, canonical_bytes

FIXTURES = (
    Path(__file__).resolve().parents[2] / "docs" / "contracts" / "fixtures" / "artifact-payloads"
)
PAYLOADS = TypeAdapter(ArtifactPayload)

SUPPORTED = ("timeseries-v1", "response-table-v1", "kpi-v1", "markdown-v1")
UNSUPPORTED = (
    "timeseries-unequal-lengths",
    "timeseries-unordered-times",
    "timeseries-miscounted-points",
    "timeseries-unsupported-schema",
    "markdown-raw-html",
    "markdown-remote-asset",
    "markdown-callback-attribute",
)


def _load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.mark.parametrize("name", SUPPORTED)
def test_supported_payload_fixtures_validate_and_canonicalize(name):
    document = _load(name)
    payload = PAYLOADS.validate_json(json.dumps(document))
    assert payload.kind == document["kind"]
    assert canonical_bytes(document) == canonical_bytes(json.loads(canonical_bytes(document)))


@pytest.mark.parametrize("name", UNSUPPORTED)
def test_unsupported_payload_fixtures_are_refused(name):
    with pytest.raises(ValidationError):
        PAYLOADS.validate_json(json.dumps(_load(name)))


def test_a_saved_series_carries_equal_length_finite_sparse_coordinates():
    series = _load("timeseries-v1")["series"]
    assert series
    for entry in series:
        lengths = {
            len(entry[field])
            for field in ("times", "timestamps", "values", "qualities", "gap_after")
        }
        assert lengths == {entry["retained_point_count"]}
        assert entry["times"] == sorted(entry["times"])
        assert all(isinstance(value, (int, float)) for value in entry["values"])
        assert entry["original_point_count"] == (
            entry["retained_point_count"] + entry["excluded_point_count"]
        )


def test_a_kpi_fixture_names_one_statistic_and_pins_every_contributor():
    kpi = _load("kpi-v1")
    assert kpi["statistic"] == "mean"
    assert len(kpi["contributors"]) == kpi["eligible_count"]
    assert kpi["value"] == sum(item["value"] for item in kpi["contributors"]) / len(
        kpi["contributors"]
    )
    for contributor in kpi["contributors"]:
        assert contributor["analysis_run_id"] and contributor["analysis_result_id"]
        assert contributor["input_manifest_id"]


def test_canonical_bytes_refuse_a_non_finite_number():
    with pytest.raises(CanonicalizationError):
        canonical_bytes({"value": float("nan")})
    with pytest.raises(CanonicalizationError):
        canonical_bytes({"value": float("-inf")})
