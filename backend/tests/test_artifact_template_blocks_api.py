"""Whole-study KPIs and their use in the response review template."""

import pytest

from tests.artifact_fixtures import (
    _board,
    _created_artifact,
    _detail,
    _instantiate,
    _kpi_spec,
    _preview,
    _put,
    _review_bindings,
    author_response,
    compute_responses,
    prepare_artifact_study,
)
from tests.artifact_fixtures import (
    artifact_study as artifact_study,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)

pytestmark = pytest.mark.integration

REVIEW = "study-response-review:v4"
FULL_WIDTH = {"width": "full", "page_break_before": False}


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


@pytest.mark.parametrize("labels", [("1", "2"), ("1", None)], ids=["fully-blocked", "mixed"])
def test_an_unset_kpi_captures_the_whole_cohort(series_study, tmp_path, labels):
    _label_blocks(series_study, labels)
    study = prepare_artifact_study(series_study, tmp_path)

    artifact_id = _created_artifact(study, _kpi_spec(study))
    kpi = _detail(study, artifact_id)["head_materialization"]["payload"]
    assert kpi["all_blocks"] is True
    assert (kpi["value"], kpi["candidate_count"], kpi["eligible_count"]) == (4.5, 2, 2)
    assert kpi["exclusions"] == {}
    assert {item["run_id"]: item["block_label"] for item in kpi["contributors"]} == dict(
        zip(map(str, study.run_ids), labels, strict=True)
    )

    summary = study.client.get(
        f"/api/experiments/{study.experiment_id}/summary", params={"limit": 1}
    )
    assert summary.status_code == 200, summary.text
    response = summary.json()["responses"][0]
    assert response["overall"]["statistics"]["mean"] == 4.5
    assert [block["statistics"]["mean"] for block in response["blocks"]] == [3.0, 6.0]


@pytest.mark.parametrize("labels", [("1", "2"), ("1", None)], ids=["fully-blocked", "mixed"])
def test_whole_study_range_counts_include_only_eligible_values(series_study, tmp_path, labels):
    study = series_study
    _label_blocks(study, labels)
    author_response(study, tmp_path, objective="within_range", range_low="3", range_high="5")
    compute_responses(study, tmp_path, study.run_ids[:1])

    artifact_id = _created_artifact(study, _kpi_spec(study, statistic="within_range_count"))
    payload = _detail(study, artifact_id)["head_materialization"]["payload"]
    assert (payload["value"], payload["candidate_count"], payload["eligible_count"]) == (1, 2, 1)
    assert payload["exclusions"] == {"uncomputed": 1}


def test_a_blocked_study_gets_one_whole_study_indicator(series_study, tmp_path):
    labels = ("1", "2")
    _label_blocks(series_study, labels)
    study = prepare_artifact_study(series_study, tmp_path)
    bindings = _review_bindings(study)

    preview = _preview(study, REVIEW, bindings)
    assert preview.status_code == 200, preview.text
    assert [(item["item_key"], item["title"]) for item in preview.json()["items"]] == [
        ("response_table", "Response review: response table"),
        ("indicator", "Response review: mean"),
        ("narrative", "Response review: Interpretation"),
    ]
    assert preview.json()["items"][2]["cites"] == ["response_table", "indicator"]

    created = _instantiate(study, REVIEW, bindings)
    assert created.status_code == 201, created.text
    detail = _board(study, created.json()["result"]["id"])
    assert [
        (item["item_key"], item["template"]["slot"], item["caption"], item["layout"])
        for item in detail["items"]
    ] == [
        ("response_table", "response_table", "Response table", FULL_WIDTH),
        ("indicator", "indicator", "Mean of the selected response", FULL_WIDTH),
        ("narrative", "narrative", "Interpretation", FULL_WIDTH),
    ]
    indicator = _payload(study, detail["items"][1])
    assert (indicator["value"], indicator["candidate_count"], indicator["eligible_count"]) == (
        4.5,
        2,
        2,
    )
    assert [citation["evidence_item_key"] for citation in detail["items"][2]["citations"]] == [
        "response_table",
        "indicator",
    ]
