"""A saved treatment comparison whose parts disagree cannot be read, saved or published."""

import json
from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.schemas.report_publication import parse_manifest
from app.schemas.treatment_comparison_artifacts import TreatmentComparisonPayload
from app.schemas.treatment_comparison_specs import TreatmentComparisonSpec
from tests.report_fixtures import fixture_payload, item, manifest_document

FIXTURE = "treatment-comparison-v1"
OTHER = "00000000-0000-4000-8000-999999999999"


def _at(document, path):
    for key in path:
        document = document[key]
    return document


def _named(change, verb, path):
    change.__name__ = f"{verb} {'.'.join(map(str, path))}"
    return change


def _set(*path, value):
    def change(document):
        _at(document, path[:-1])[path[-1]] = value

    return _named(change, "set", path)


def _drop(*path):
    def change(document):
        del _at(document, path[:-1])[path[-1]]

    return _named(change, "drop", path)


def _repeat(*path):
    def change(document):
        rows = _at(document, path)
        rows.append(deepcopy(rows[0]))

    return _named(change, "repeat", path)


def _case(parameter):
    return parameter.__name__ if callable(parameter) else "refused"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_set("runs", 0, "data_revision", value="999"), "same runs in order"),
        (_drop("input_revisions", 0), "same runs in order"),
        (_drop("treatments", 0, "run_ids", 0), "exactly one treatment"),
        (_set("display", "panel_ids", 0, value="a" * 64), "no computed result"),
        (_repeat("treatment_grids"), "Each panel must appear once"),
        (_drop("treatment_series", 0), "one line and one summary per treatment"),
        (_drop("treatment_summaries", 0), "one line and one summary per treatment"),
        (_drop("summary_inputs", 0), "needs its summary inputs"),
        (_set("treatment_grids", 0, "times", 1, value=0.0), "Grid times must increase"),
        (_drop("treatment_grids", 0, "times", 0), "columns must match its grid"),
        (_drop("treatment_series", 0, "sd", 0), "columns must match its grid"),
        (_set("treatment_series", 0, "n", 0, value=3), "counts must agree with its statistics"),
        (_set("treatment_series", 0, "mean", 0, value=None), "counts must agree"),
        (_set("treatment_series", 0, "sd", 0, value=None), "counts must agree"),
        (_drop("treatment_series", 3, "excluded_runs", 0), "include or exclude each run"),
        (_drop("summary_inputs", 0, "members", 0), "contributing run has no input"),
        (_repeat("summary_inputs", 0, "members"), "must belong to a contributing run"),
        (
            _set("summary_inputs", 0, "members", 0, "summary", value=None),
            "must count the run summaries",
        ),
        (_set("retained_point_count", value=11), "must count the saved line positions"),
        (_drop("time_inputs", 0), "Each requested time needs its inputs"),
        (_drop("at_time_results", 0), "Each requested time needs its inputs"),
        (_drop("time_inputs", 0, "cells", 0), "one cell per run"),
        (_set("time_inputs", 0, "cells", 0, "reason", value="tie"), "or a reason"),
        (_set("time_inputs", 0, "cells", 0, "identity", value=7), "or a reason"),
        (_set("at_time_results", 0, "n", value=1), "must pool the runs it does not exclude"),
        (_drop("t_quantiles", "2"), "needs its t quantile"),
        (_drop("acquisitions", 0), "must be those that contribute"),
        (_set("acquisitions", 0, "run_id", value=OTHER), "must be those that contribute"),
        (_repeat("acquisitions"), "Each acquisition must appear once"),
        (_drop("sources", 0), "sources must be those"),
        (_set("sources", 0, "data_source_id", value=OTHER), "sources must be those"),
    ],
    ids=_case,
)
def test_a_payload_whose_parts_disagree_is_refused(change, message):
    document = fixture_payload(FIXTURE)
    change(document)

    with pytest.raises(ValidationError, match=message):
        TreatmentComparisonPayload.model_validate_json(json.dumps(document))


def test_an_acquisition_with_neither_a_source_nor_a_manual_entry_is_refused():
    document = fixture_payload(FIXTURE)
    [typed] = [row for row in document["acquisitions"] if row["manual_entry_ids"]]
    typed["manual_entry_ids"] = []

    with pytest.raises(ValidationError, match="needs a source or a manual entry"):
        TreatmentComparisonPayload.model_validate_json(json.dumps(document))


def _definition():
    payload = fixture_payload(FIXTURE)
    return {
        "kind": payload["kind"],
        "schema_version": 1,
        "title": "Titer and glucose by setpoint",
        "request": payload["request"],
        "display": payload["display"],
        "capture": {
            "at_times": deepcopy(payload["request"]["at_times"]),
            **{
                key: payload[key]
                for key in ("fingerprint", "catalog_fingerprint", "input_revisions")
            },
        },
    }


def test_the_definition_behind_the_payload_round_trips():
    definition = _definition()

    spec = TreatmentComparisonSpec.model_validate_json(json.dumps(definition))

    assert spec.model_dump(mode="json") == definition


@pytest.mark.parametrize(
    ("change", "location"),
    [
        (_repeat("display", "panel_ids"), ("display",)),
        (_set("display", "panel_ids", value=[]), ("display", "panel_ids")),
        (
            _set("display", "summary_columns", 2, "requested_hours", value=9.0),
            (),
        ),
        (_drop("display", "summary_columns", 2, "requested_hours"), ("display",)),
        (
            _set("display", "summary_columns", 0, "requested_hours", value=1.0),
            ("display",),
        ),
        (_drop("capture", "input_revisions", 0), ()),
        (_drop("capture", "at_times"), ()),
        (_set("capture", "at_times", 0, "requested_hours", value=9.0), ()),
        (_set("request", "alignment", value="absolute"), ("request",)),
        (_set("request", "group_by", value="run"), ("request",)),
        (_set("request", "at_times", 0, "requested_hours", value=None), ("request",)),
    ],
    ids=_case,
)
def test_a_definition_that_does_not_describe_one_comparison_is_refused(change, location):
    definition = _definition()
    change(definition)

    with pytest.raises(ValidationError) as refusal:
        TreatmentComparisonSpec.model_validate_json(json.dumps(definition))

    assert {error["loc"][: len(location)] for error in refusal.value.errors()} == {location}


def test_an_overlay_draws_at_most_two_panels_and_a_grid_draws_more():
    definition = _definition()
    drawn, *_ = definition["display"]["panel_ids"]
    definition["display"]["panel_ids"] = [drawn, "a" * 64, "b" * 64]

    definition["display"]["view"] = "grid"
    TreatmentComparisonSpec.model_validate_json(json.dumps(definition))

    definition["display"]["view"] = "overlay"
    with pytest.raises(ValidationError, match="An overlay draws at most 2 panels"):
        TreatmentComparisonSpec.model_validate_json(json.dumps(definition))


def _edition(payload):
    return manifest_document([item(0, payload, title="Titer and glucose by setpoint")])


def test_an_edition_counts_the_drawn_panels_and_every_saved_position():
    payload = fixture_payload(FIXTURE)
    payload["display"]["panel_ids"] = payload["display"]["panel_ids"][:1]

    counts = parse_manifest(_edition(payload)).counts

    assert (counts.chart_panels, counts.retained_points) == (1, 10)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_drop("evidence", "runs", 0), "outside the cohort"),
        (_set("evidence", "runs", 0, "data_revision", value="999"), "at another revision"),
        (
            _set("evidence", "experiments", 0, "context_revision", value="999"),
            "unpinned study context",
        ),
        (_set("evidence", "catalog_fingerprint", value="f" * 64), "read a different catalog"),
        (_set("evidence", "catalogue_epoch", value="1"), "at a later catalogue epoch"),
        (_set("counts", "chart_panels", value=1), "counts must equal the totals"),
        (_set("counts", "retained_points", value=9), "counts must equal the totals"),
    ],
    ids=_case,
)
def test_an_edition_that_disagrees_with_its_comparison_is_refused(change, message):
    document = _edition(fixture_payload(FIXTURE))
    change(document)

    with pytest.raises(ValidationError, match=message):
        parse_manifest(document)


@pytest.mark.parametrize("times", [[], [0.0]], ids=["no position", "no value at its position"])
def test_a_comparison_that_drew_no_value_cannot_be_published(times):
    payload = fixture_payload(FIXTURE)
    [drawn, _] = payload["display"]["panel_ids"]
    payload["display"]["panel_ids"] = [drawn]
    [grid] = [row for row in payload["treatment_grids"] if row["panel_id"] == drawn]
    grid["times"] = times
    for line in payload["treatment_series"]:
        if line["panel_id"] == drawn:
            empty = [None] * len(times)
            line.update(n=[0] * len(times), mean=empty, sd=empty, min=empty, max=empty)
    payload["retained_point_count"] = sum(len(line["mean"]) for line in payload["treatment_series"])

    with pytest.raises(ValidationError, match="must draw at least one value"):
        parse_manifest(_edition(payload))
