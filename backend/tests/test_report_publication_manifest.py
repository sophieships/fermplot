"""The frozen publication manifest refuses every document that could not be rendered honestly."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.digests import ARTIFACT_V1, canonical_bytes
from app.models.domain import REPORT_ITEM_LIMIT
from app.schemas.report_publication import manifest_digest, parse_manifest
from tests.report_fixtures import (
    build_manifest,
    fixture_payload,
    four_kind_items,
    item,
    manifest_document,
)


def _refused(document: dict, fragment: str) -> None:
    with pytest.raises(ValidationError) as failure:
        parse_manifest(document)
    assert fragment in str(failure.value)


def test_the_four_kind_document_validates_with_its_derived_totals():
    manifest = build_manifest()
    assert [entry.kind for entry in manifest.items] == [
        "timeseries:v1",
        "response_table:v1",
        "kpi:v1",
        "markdown:v1",
    ]
    assert manifest.counts.items == 4
    assert manifest.counts.chart_panels == 1
    assert (
        manifest.counts.retained_points == fixture_payload("timeseries-v1")["retained_point_count"]
    )
    assert len(manifest.evidence.runs) >= 2
    assert manifest.evidence.catalogue_epoch == "45"


def test_the_manifest_digest_is_canonical_over_key_order_and_whitespace():
    document = manifest_document()
    reordered = json.loads(json.dumps(document, sort_keys=True, indent=2))
    reordered["items"] = [dict(reversed(list(entry.items()))) for entry in reordered["items"]]
    first = manifest_digest(parse_manifest(document))
    second = manifest_digest(parse_manifest(reordered))
    assert first == second
    assert len(first) == 64
    changed = manifest_document(title="Titer study, edition 1 (revised)")
    assert manifest_digest(parse_manifest(changed)) != first


def test_a_pinned_hash_that_disagrees_with_its_frozen_payload_is_refused():
    items = four_kind_items()
    items[0]["payload_hash"] = "0" * 64
    _refused(manifest_document(items), "payload hash must match its frozen payload")


def test_a_payload_of_another_kind_than_the_pin_is_refused():
    items = four_kind_items()
    items[0]["kind"] = "markdown:v1"
    _refused(manifest_document(items), "kind")


def test_an_item_consuming_a_run_outside_the_cohort_is_refused():
    document = manifest_document()
    document["evidence"]["runs"] = document["evidence"]["runs"][1:]
    _refused(document, "outside the cohort")


def test_an_item_consuming_a_run_at_another_revision_is_refused():
    document = manifest_document()
    document["evidence"]["runs"][0]["data_revision"] = "7"
    _refused(document, "at another revision")


def test_catalogue_fingerprints_must_agree_at_the_same_epoch():
    document = manifest_document()
    document["evidence"]["catalog_fingerprint"] = "f" * 64
    _refused(document, "read a different catalog")


def test_totals_that_disagree_with_the_items_are_refused():
    document = manifest_document()
    document["counts"]["chart_panels"] = 2
    _refused(document, "counts must equal the totals")
    document = manifest_document()
    document["counts"]["payload_bytes"] += 1
    _refused(document, "counts must equal the totals")


def test_an_empty_timeseries_item_blocks_publication():
    payload = fixture_payload("timeseries-v1")
    payload.update(
        series=[],
        retained_point_count=0,
        original_point_count=0,
        excluded_point_count=0,
        discovered_series=0,
    )
    _refused(
        manifest_document([item(0, payload, title="Empty")]),
        "timeseries item with no series cannot be published",
    )


def test_a_kpi_with_no_eligible_result_blocks_publication():
    payload = fixture_payload("kpi-v1")
    payload.update(value=None, eligible_count=0, contributors=[])
    _refused(
        manifest_document([item(0, payload, title="KPI")]),
        "KPI with no eligible result cannot be published",
    )


def test_every_review_subject_must_be_acknowledged_exactly_once():
    document = manifest_document()
    document["acknowledgements"][3] = document["acknowledgements"][0]
    _refused(document, "acknowledged exactly once")
    document = manifest_document()
    document["acknowledgements"] = document["acknowledgements"][:3]
    _refused(document, "at least 4 items")


def test_item_order_and_identity_are_enforced():
    items = four_kind_items()
    items[2]["position"] = 3
    _refused(manifest_document(items), "ordered by position")
    items = four_kind_items()
    items[1]["item_key"] = items[0]["item_key"]
    _refused(manifest_document(items), "Item keys must be unique")


def test_a_document_warning_may_only_name_an_item_of_the_document():
    warning = {"code": "stale", "message": "An input changed after capture", "item_key": "ghost"}
    _refused(manifest_document(warnings=[warning]), "only name an item of this document")
    accepted = build_manifest(warnings=[{**warning, "item_key": "timeseries-v1-1"}])
    assert accepted.counts.warnings == 1


def test_twenty_four_items_are_the_ceiling():
    manifest = build_manifest(four_kind_items(copies=6))
    assert len(manifest.items) == REPORT_ITEM_LIMIT
    assert manifest.counts.chart_panels == 6
    items = four_kind_items(copies=6) + [
        item(24, fixture_payload("markdown-v1"), title="One too many", key="extra")
    ]
    _refused(manifest_document(items), "at most 24 items")


def test_unknown_fields_and_unpinned_current_references_are_refused():
    _refused(manifest_document(current_head=True), "Extra inputs are not permitted")
    items = four_kind_items()
    items[0]["materialization_id"] = None
    _refused(manifest_document(items), "UUID input should be a string")


FIXTURES = Path(__file__).resolve().parents[2] / "docs/contracts/fixtures/report-publications"


def test_the_shared_manifest_fixtures_are_the_builder_output():
    """The Zod mirror validates these files; both sides must see the same bytes."""
    stored = json.loads((FIXTURES / "four-kinds.json").read_text())
    built = json.loads(canonical_bytes(manifest_document(four_kind_items()), ARTIFACT_V1))
    assert stored == built
    manifest = parse_manifest(stored)
    assert len(manifest.items) == 4


def test_actual_coordinates_cannot_bypass_the_retained_point_ceiling():
    payload = fixture_payload("timeseries-v1")
    series = payload["series"][0]
    count = 96_001
    series.update(
        times=[float(index) for index in range(count)],
        values=[1.0] * count,
        timestamps=[None] * count,
        qualities=["good"] * count,
        gap_after=[False] * count,
        observation_origins=[series["observation_origins"][0]] * count,
        retained_point_count=count,
        original_point_count=count,
        excluded_point_count=0,
    )
    payload.update(
        series=[series], retained_point_count=1, original_point_count=1, excluded_point_count=0
    )
    document = manifest_document([item(0, payload, title="Undercounted coordinates")])
    assert document["counts"]["payload_bytes"] < 16 * 1024**2
    _refused(document, "retained point count must equal its series coordinates")


def test_two_series_without_coordinates_block_publication():
    payload = fixture_payload("timeseries-v1")
    assert len(payload["series"]) == 2
    for series in payload["series"]:
        for key in (
            "observation_origins",
            "times",
            "timestamps",
            "values",
            "qualities",
            "gap_after",
        ):
            series[key] = []
        series.update(original_point_count=0, retained_point_count=0, excluded_point_count=0)
    payload.update(original_point_count=0, retained_point_count=0, excluded_point_count=0)
    _refused(
        manifest_document([item(0, payload, title="Empty coordinates")]),
        "timeseries item must retain at least one point",
    )


@pytest.mark.parametrize("declared", [0, 1, 999])
def test_publication_service_rejects_an_inconsistent_series_total(declared):
    from types import SimpleNamespace

    from app.schemas.artifacts import SeriesPayload
    from app.services.report_publication import PublicationRefused, _assert_conspicuous_outcomes

    payload = SeriesPayload.model_validate_json(json.dumps(fixture_payload("timeseries-v1")))
    payload = payload.model_copy(update={"retained_point_count": declared})
    pin = SimpleNamespace(payload=payload, pin=SimpleNamespace(item_key="chart"))
    with pytest.raises(PublicationRefused) as failure:
        _assert_conspicuous_outcomes(pin)
    assert failure.value.detail["code"] == "publication_item_unsupported"


@pytest.mark.parametrize("name", ["narrative-only", "repeated-materialization"])
def test_shared_valid_board_shape_fixtures(name):
    manifest = parse_manifest(json.loads((FIXTURES / f"{name}.json").read_text()))
    if name == "narrative-only":
        assert manifest.evidence.runs == []
        assert manifest.items[0].kind == "markdown:v1"
    else:
        assert manifest.items[0].materialization_id == manifest.items[1].materialization_id
        assert manifest.items[0].item_key != manifest.items[1].item_key


def test_pre_refresh_frozen_response_cells_keep_exact_payload_bytes_and_hashes():
    document = manifest_document()
    response = next(entry for entry in document["items"] if entry["kind"] == "response_table:v1")
    cells = [cell for row in response["payload"]["matrix"]["rows"] for cell in row["cells"]]
    assert cells and all(
        "refresh" not in cell and "resolver_implementation_digest" not in cell for cell in cells
    )
    parsed = parse_manifest(document)
    restored = parsed.model_dump(mode="json")
    assert canonical_bytes(restored["items"][1]["payload"], ARTIFACT_V1) == canonical_bytes(
        response["payload"], ARTIFACT_V1
    )
    assert restored["items"][1]["payload_hash"] == response["payload_hash"]
