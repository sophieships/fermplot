"""The shared payload fixtures the frontend validates against the same closed schemas."""

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from app.core.digests import ARTIFACT_V1, canonical_object, payload_digest
from app.schemas.artifacts import ArtifactPayload

FIXTURES = (
    Path(__file__).resolve().parents[2] / "docs" / "contracts" / "fixtures" / "artifact-payloads"
)
PAYLOADS = TypeAdapter(ArtifactPayload)

# The backend owns these digests. Pinning them here is what makes the fixtures a shared
# contract: a change to the canonical profile or to a payload's shape has to be an
# explicit edit of this table, not a silently regenerated file.
SUPPORTED = {
    "timeseries-v1": "0f97fe8ccbb36cf2113eed48475684d6c6ad341ded0e365b905f708f39b1e459",
    "timeseries-v1-conditions": "ca3b71790f189e6bf2991b9490d6b25d71f45c39a5143c534af407986f74b3cd",
    "timeseries-missing-series": (
        "b244bf9e06197c32c1b6df0d253b48ad47b0e9b53a005460a0a38c3b40e018eb"
    ),
    "response-table-v1": "9cfffdd52bbacd26dad75539458fff94f3b051197346e29686133dae10d013d1",
    "kpi-v1": "e1d5811894c617a25c2e23a8c430ba2fafa61c63f599179fcc88444e0afb656f",
    "kpi-v1-before-all-blocks": (
        "c8c07be5b08e4dbb833bf5d6028df98e2eb010ea73218eb211e06e82211243c3"
    ),
    "kpi-v1-before-run-labels": (
        "0dac4f6a6101e242fa39ce64e57f63aa340c2a1c624648bb572c7e525839c371"
    ),
    "markdown-v1": "3ae3ffd7063ad8cc9863b6df41fffe5be3468f7c5d314c1344be955a748797bf",
    "treatment-comparison-v1": "8ec3618eecf42b1d2807d64a2ddc36f592f3c45b0ce2a9cba423612bce5d0c57",
}
UNSUPPORTED = (
    "timeseries-unequal-lengths",
    "timeseries-unordered-times",
    "timeseries-miscounted-points",
    "timeseries-unsupported-schema",
    "markdown-raw-html",
    "markdown-remote-asset",
    "markdown-callback-attribute",
)


TIMESERIES_VARIANTS = {
    "timeseries-unequal-lengths": ("values", [1.0, 3.0]),
    "timeseries-unordered-times": ("times", [2.0, 1.0, 0.0]),
    "timeseries-miscounted-points": ("excluded_point_count", 1),
    "timeseries-unsupported-schema": ("schema_version", 2),
}


def _load(name):
    source = "timeseries-v1" if name in TIMESERIES_VARIANTS else name
    document = json.loads((FIXTURES / f"{source}.json").read_text())
    if name in TIMESERIES_VARIANTS:
        field, value = TIMESERIES_VARIANTS[name]
        target = document if field == "schema_version" else document["series"][0]
        target[field] = value
    return document


@pytest.mark.parametrize(("name", "payload_hash"), sorted(SUPPORTED.items()))
def test_supported_payload_fixtures_validate_and_round_trip_to_their_pinned_digest(
    name, payload_hash
):
    document = _load(name)
    payload = PAYLOADS.validate_json(json.dumps(document))
    assert payload_digest(canonical_object(document, ARTIFACT_V1)) == payload_hash
    reserialized = PAYLOADS.dump_python(payload, mode="json")
    assert payload_digest(canonical_object(reserialized, ARTIFACT_V1)) == payload_hash


@pytest.mark.parametrize("name", UNSUPPORTED)
def test_unsupported_payload_fixtures_are_refused(name):
    with pytest.raises(ValidationError):
        PAYLOADS.validate_json(json.dumps(_load(name)))


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("values", [float("inf"), 0.0, 0.0]),
        ("times", [float("nan"), 1.0, 2.0]),
        ("median_interval_hours", float("inf")),
    ),
)
def test_a_saved_series_refuses_a_non_finite_coordinate(field, value):
    document = _load("timeseries-v1")
    document["series"][0][field] = value
    with pytest.raises(ValidationError) as refusal:
        PAYLOADS.validate_json(json.dumps(document))
    assert f"series.0.{field}" in str(refusal.value)


def test_the_kpi_fixture_reports_the_mean_of_exactly_the_runs_it_pins():
    kpi = _load("kpi-v1")
    contributed = [item["value"] for item in kpi["contributors"]]
    assert kpi["statistic"] == "mean"
    assert kpi["eligible_count"] == len(contributed)
    assert kpi["value"] == pytest.approx(sum(contributed) / len(contributed))


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("timeseries-unequal-lengths", "Every series coordinate must have the same length"),
        (
            "timeseries-miscounted-points",
            "Retained and excluded points must account for the original count",
        ),
        ("timeseries-unordered-times", "points must be sorted by time_hours"),
    ],
)
def test_series_coordinate_refusals_preserve_model_error_paths(name, message):
    from app.schemas.scientific_queries import QuerySeries

    document = _load(name)
    with pytest.raises(ValidationError) as artifact_error:
        PAYLOADS.validate_json(json.dumps(document))
    error = artifact_error.value.errors()[0]
    assert error["loc"] == ("timeseries:v1", "series", 0)
    assert error["msg"] == f"Value error, {message}"
    series = document["series"][0].copy()
    del series["series_id"]
    del series["run_label"]
    with pytest.raises(ValidationError) as query_error:
        TypeAdapter(list[QuerySeries]).validate_json(json.dumps([series]))
    error = query_error.value.errors()[0]
    assert error["loc"] == (0,)
    assert error["msg"] == f"Value error, {message}"
