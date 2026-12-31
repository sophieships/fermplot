"""Saving the treatment comparison a reader reviewed in Compare."""

from uuid import uuid4

import pytest

from tests.artifact_fixtures import _create, _created_artifact, _detail
from tests.artifact_fixtures import series_study as series_study
from tests.report_publication_fixtures import _artifact
from tests.scientific_query_fixtures import comparison_body
from tests.treatment_comparison_fixtures import (
    AT_TIMES,
    TITER,
    TITER_VALUES,
    mark_reading_invalid,
    panel_of,
    review_treatments,
    reviewed_spec,
)
from tests.treatment_comparison_fixtures import grouped_study as grouped_study

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("series_study", [TITER_VALUES], indirect=True),
]

REVIEWED = (
    "calculation_version",
    "fingerprint",
    "catalog_fingerprint",
    "input_revisions",
    "metrics",
    "alignment",
    "treatments",
    "treatment_grids",
    "treatment_series",
    "treatment_summaries",
    "t_quantiles",
    "at_time_results",
    "missing_series",
    "quality_filter",
    "quality_exclusions",
    "eligibility_exclusions",
    "warnings",
)


def test_a_saved_comparison_holds_the_reviewed_sensor_and_assay_results(grouped_study):
    study = grouped_study
    first, second, third, fourth = map(str, study.run_ids)
    compared = review_treatments(study, at_times=AT_TIMES)
    titer, glucose = panel_of(compared, TITER), panel_of(compared, "glucose")
    columns = [
        {"metric_code": "glucose", "aggregation": "last"},
        {"metric_code": "glucose", "aggregation": "at_t", "requested_hours": 1},
    ]
    spec = reviewed_spec(compared, panel_ids=[glucose], summary_columns=columns)

    chart, saved = _artifact(study, spec)

    payload = saved["payload"]
    assert {key: payload[key] for key in REVIEWED} == {key: compared[key] for key in REVIEWED}
    assert payload["request"] == spec["request"]
    assert payload["display"] == spec["display"]
    assert {grid["panel_id"] for grid in payload["treatment_grids"]} == {titer, glucose}
    assert [run["name"] for run in payload["runs"]] == [f"Artifact run {i}" for i in range(4)]
    assert payload["retained_point_count"] == sum(
        len(line["mean"]) for line in payload["treatment_series"]
    )
    [excluded] = payload["quality_exclusions"]
    assert (excluded["run_id"], excluded["quality"], excluded["count"]) == (second, "bad", 1)

    alone = comparison_body(
        study.client.post(
            "/api/runs/compare",
            json={**spec["request"], "series_representation": "acquisition-v2", "group_by": "run"},
        )
    )
    native = {
        (series["variable_name"], series["run_id"]): series["summary"]
        for series in [*alone["series"], *alone["assay_series"]]
    }
    members = {
        panel["panel_id"]: {row["run_id"]: row["summary"] for row in panel["members"]}
        for panel in payload["summary_inputs"]
    }
    assert members == {
        titer: {run_id: native[TITER, run_id] for run_id in (first, second, third, fourth)},
        glucose: {run_id: native["glucose", run_id] for run_id in (first, second, third)},
    }

    cells = {
        (column["metric_code"], cell["run_id"]): (cell["value"], cell["observation_hours"])
        for column in payload["time_inputs"]
        for cell in column["cells"]
    }
    assert cells == {
        **{
            (TITER, run_id): (value, 1)
            for run_id, value in zip((first, second, third, fourth), (3, 6, 10, 8), strict=True)
        },
        ("glucose", first): (6, 1),
        ("glucose", second): (12, 0),
        ("glucose", third): (3, 1),
        ("glucose", fourth): (None, None),
    }
    assert chart["kind"] == "treatment_comparison:v1"


def test_every_contributing_acquisition_names_its_source_or_its_manual_entry(grouped_study):
    study = grouped_study
    first, second, third, _ = map(str, study.run_ids)
    compared = review_treatments(study)
    _, saved = _artifact(study, reviewed_spec(compared))
    payload = saved["payload"]
    glucose = panel_of(compared, "glucose")
    [members] = [
        panel["members"] for panel in payload["summary_inputs"] if panel["panel_id"] == glucose
    ]
    acquisitions = {row["id"]: row for row in payload["acquisitions"]}
    origins = {row["run_id"]: acquisitions[row["acquisition_id"]] for row in members}
    digests = {row["data_source_id"]: row["sha256"] for row in payload["sources"]}

    assert len(acquisitions) == 7
    for run_id in (first, second):
        [source] = origins[run_id]["data_source_ids"]
        assert len(digests[source]) == 64
        assert origins[run_id]["manual_entry_ids"] == []
    assert origins[third]["data_source_ids"] == []
    assert origins[third]["manual_entry_ids"] == [study.manual_result_id]


def test_a_review_that_also_drew_individual_runs_saves_the_same_grouped_results(grouped_study):
    study = grouped_study
    grouped = review_treatments(study)
    with_members = review_treatments(study, include_members=True)
    assert with_members["fingerprint"] != grouped["fingerprint"]
    spec = reviewed_spec(with_members)

    chart, saved = _artifact(study, spec)
    _, plain = _artifact(study, reviewed_spec(grouped))

    assert saved["payload"] == plain["payload"]
    kept = _detail(study, chart["id"])["head_version"]["spec"]["capture"]
    assert kept["fingerprint"] == with_members["fingerprint"]


@pytest.mark.parametrize("identity", ["fingerprint", "catalog_fingerprint", "input_revisions"])
def test_a_definition_with_another_reviewed_identity_saves_nothing(grouped_study, identity):
    study = grouped_study
    spec = reviewed_spec(review_treatments(study))
    capture = spec["capture"]
    if identity == "input_revisions":
        first = capture[identity][0]
        first["data_revision"] = str(int(first["data_revision"]) + 1)
    else:
        capture[identity] = "0" * 64

    refused = _create(study, spec)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "compare_capture_inputs_changed"
    assert study.client.get("/api/artifacts").json()["items"] == []


def test_a_drawn_panel_the_comparison_did_not_compute_is_refused(grouped_study):
    study = grouped_study
    compared = review_treatments(study, metrics=["glucose"])
    absent = "a" * 64
    spec = reviewed_spec(compared, panel_ids=[panel_of(compared, "glucose"), absent])

    refused = _create(study, spec)

    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["panel_ids"]) == (
        "artifact_comparison_panel_unavailable",
        [absent],
    )


def test_a_run_the_reader_cannot_see_is_not_found(grouped_study):
    study = grouped_study
    spec = reviewed_spec(review_treatments(study))
    hidden = str(uuid4())
    spec["request"]["run_ids"][0] = hidden
    spec["capture"]["input_revisions"][0]["run_id"] = hidden

    preview = study.client.post("/api/artifacts/preview", json={"spec": spec})
    for refused in (_create(study, spec), preview):
        assert refused.status_code == 404, refused.text
        assert refused.json()["detail"]["code"] == "not_found"


def test_a_requested_time_changed_after_the_review_saves_nothing(grouped_study):
    study = grouped_study
    column = {"metric_code": TITER, "aggregation": "at_t", "requested_hours": 1}
    spec = reviewed_spec(review_treatments(study, at_times=AT_TIMES), summary_columns=[column])
    spec["request"]["at_times"][0]["requested_hours"] = 2
    column["requested_hours"] = 2

    refused = _create(study, spec)

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "invalid_artifact_request"
    assert study.client.get("/api/artifacts").json()["items"] == []


def test_a_saved_comparison_keeps_its_results_after_the_data_and_names_change(grouped_study):
    study = grouped_study
    compared = review_treatments(study, at_times=AT_TIMES)
    artifact_id = _created_artifact(study, reviewed_spec(compared))
    before = _detail(study, artifact_id)["head_materialization"]

    mark_reading_invalid(study, study.run_ids[2], 12.0)
    assert (
        review_treatments(study, at_times=AT_TIMES)["treatment_series"]
        != (compared["treatment_series"])
    )

    after = _detail(study, artifact_id)["head_materialization"]
    assert (after["payload_hash"], after["payload"]) == (before["payload_hash"], before["payload"])
