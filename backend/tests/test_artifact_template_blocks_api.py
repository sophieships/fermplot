"""The review template's indicator: one KPI per block the summary reports, side by side."""

import pytest

from app.services import artifact_templates as templates
from tests.artifact_fixtures import (
    _board,
    _counted_preparation,
    _counts,
    _instantiate,
    _preview,
    _put,
    _review_bindings,
    prepare_artifact_study,
)
from tests.artifact_fixtures import (
    artifact_study as artifact_study,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)

pytestmark = pytest.mark.integration

REVIEW = "study-response-review:v2"
FULL_WIDTH = {"column_span": 12, "row_span": 1}


def _label_blocks(study, labels):
    """Give the study's design units these block labels in order; ``None`` leaves one unblocked."""
    units = study.client.get(f"/api/experiments/{study.experiment_id}/design-units").json()
    labelled = _put(
        study.client,
        study.experiment_id,
        "design-units",
        {
            "units": [
                {"id": unit["id"], "block_label": label}
                for unit, label in zip(units["units"], labels, strict=True)
                if label is not None
            ]
        },
    )
    assert labelled.status_code == 200, labelled.text


def _payload(study, item):
    return study.client.get(f"/api/artifacts/{item['artifact_id']}").json()["head_materialization"][
        "payload"
    ]


def test_an_unblocked_study_keeps_one_full_width_indicator(artifact_study):
    bindings = _review_bindings(artifact_study)
    preview = _preview(artifact_study, REVIEW, bindings)
    assert preview.status_code == 200, preview.text
    assert [(item["item_key"], item["title"]) for item in preview.json()["items"]] == [
        ("response_table", "Response review: response table"),
        ("indicator", "Response review: mean"),
        ("narrative", "Response review: Interpretation"),
    ]

    created = _instantiate(artifact_study, REVIEW, bindings)
    assert created.status_code == 201, created.text
    detail = _board(artifact_study, created.json()["result"]["id"])
    assert [
        (item["item_key"], item["template"]["slot"], item["caption"], item["layout"])
        for item in detail["items"]
    ] == [
        ("response_table", "response_table", "Response table", FULL_WIDTH),
        ("indicator", "indicator", "Mean of the selected response", FULL_WIDTH),
        ("narrative", "narrative", "Interpretation", FULL_WIDTH),
    ]
    indicator = _payload(artifact_study, detail["items"][1])
    assert (indicator["block_label"], indicator["eligible_count"]) == (None, 2)
    assert [citation["evidence_item_key"] for citation in detail["items"][2]["citations"]] == [
        "response_table",
        "indicator",
    ]


@pytest.mark.parametrize(
    ("labels", "phrases"),
    [
        (("1", "2"), ("block 1", "block 2")),
        (("1", None), ("block 1", "unblocked runs")),
    ],
)
def test_a_blocked_study_gets_one_indicator_per_block_side_by_side(
    series_study, tmp_path, labels, phrases
):
    _label_blocks(series_study, labels)
    study = prepare_artifact_study(series_study, tmp_path)
    bindings = _review_bindings(study)

    preview = _preview(study, REVIEW, bindings)
    assert preview.status_code == 200, preview.text
    assert [(item["item_key"], item["title"]) for item in preview.json()["items"]] == [
        ("response_table", "Response review: response table"),
        ("indicator-1", f"Response review: mean, {phrases[0]}"),
        ("indicator-2", f"Response review: mean, {phrases[1]}"),
        ("narrative", "Response review: Interpretation"),
    ]
    assert preview.json()["items"][3]["cites"] == ["response_table", "indicator-1", "indicator-2"]

    created = _instantiate(study, REVIEW, bindings)
    assert created.status_code == 201, created.text
    detail = _board(study, created.json()["result"]["id"])
    assert [
        (item["item_key"], item["template"]["slot"], item["caption"], item["layout"]["column_span"])
        for item in detail["items"]
    ] == [
        ("response_table", "response_table", "Response table", 12),
        ("indicator-1", "indicator", f"Mean of the selected response, {phrases[0]}", 6),
        ("indicator-2", "indicator", f"Mean of the selected response, {phrases[1]}", 6),
        ("narrative", "narrative", "Interpretation", 12),
    ]
    indicators = [_payload(study, item) for item in detail["items"][1:3]]
    assert [
        (payload["block_label"], [entry["run_id"] for entry in payload["contributors"]])
        for payload in indicators
    ] == [(label, [str(run_id)]) for label, run_id in zip(labels, study.run_ids, strict=True)]
    for payload in indicators:
        assert payload["value"] == pytest.approx(payload["contributors"][0]["value"])
    assert [citation["evidence_item_key"] for citation in detail["items"][3]["citations"]] == [
        "response_table",
        "indicator-1",
        "indicator-2",
    ]


def test_blocks_past_a_board_s_capacity_refuse_before_any_item_is_prepared(
    series_study, tmp_path, monkeypatch
):
    _label_blocks(series_study, ("1", "2"))
    study = prepare_artifact_study(series_study, tmp_path)
    monkeypatch.setattr(templates, "BOARD_ITEM_LIMIT", 3)
    prepared = _counted_preparation(monkeypatch)
    before = _counts(study.engine)

    refused = _instantiate(study, REVIEW, _review_bindings(study))
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "template_item_limit_exceeded",
        "requested": 4,
        "allowed": 3,
    }
    assert prepared == []
    assert _counts(study.engine) == before
