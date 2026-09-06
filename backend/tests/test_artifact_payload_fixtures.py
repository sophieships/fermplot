"""The shared payload fixtures the frontend validates against the same closed schemas."""

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from app.schemas.artifacts import ArtifactPayload
from app.services.artifact_canonical import canonical_object, payload_digest

FIXTURES = (
    Path(__file__).resolve().parents[2] / "docs" / "contracts" / "fixtures" / "artifact-payloads"
)
PAYLOADS = TypeAdapter(ArtifactPayload)

# The backend owns these digests. Pinning them here is what makes the fixtures a shared
# contract: a change to the canonical profile or to a payload's shape has to be an
# explicit edit of this table, not a silently regenerated file.
SUPPORTED = {
    "timeseries-v1": "22cbe48e68807a9cf24c1cd116d5f721e4e3f75ba0b956542c2f687e6a852535",
    "response-table-v1": "56ffb848e7d806176817f2cd01660933142d7a3850bf24eb1c70f807721cdca0",
    "kpi-v1": "0dac4f6a6101e242fa39ce64e57f63aa340c2a1c624648bb572c7e525839c371",
    "markdown-v1": "3ae3ffd7063ad8cc9863b6df41fffe5be3468f7c5d314c1344be955a748797bf",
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


def _load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.mark.parametrize(("name", "payload_hash"), sorted(SUPPORTED.items()))
def test_supported_payload_fixtures_validate_and_hash_to_their_pinned_digest(name, payload_hash):
    document = _load(name)
    PAYLOADS.validate_json(json.dumps(document))
    assert payload_digest(canonical_object(document)) == payload_hash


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
