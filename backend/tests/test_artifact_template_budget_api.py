"""Starter templates: one aggregate budget and deadline cover every item a template prepares."""

import pytest

from app.schemas.scientific_queries import QueryRefusal
from app.services import artifact_templates as templates
from app.services import starter_templates
from app.services.scientific_queries import QueryRefused
from tests.artifact_fixtures import (
    _comparison_bindings,
    _counted_preparation,
    _counts,
    _preview,
    _timeseries_spec,
)
from tests.artifact_fixtures import (
    artifact_study as artifact_study,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)

pytestmark = pytest.mark.integration

COMPARISON = "run-comparison:v1"
DOCUMENT = "study-review-document:v1"


def test_one_aggregate_budget_covers_every_item_and_refuses_the_whole_preview(
    artifact_study, monkeypatch
):
    bindings = {
        **_comparison_bindings(artifact_study),
        "experiment_id": str(artifact_study.experiment_id),
    }
    admitted = _preview(artifact_study, DOCUMENT, bindings)
    assert admitted.status_code == 200, admitted.text
    items = admitted.json()["items"]
    first = items[0]["payload_bytes"]
    total = admitted.json()["total_payload_bytes"]
    assert total > first

    monkeypatch.setattr(templates, "AGGREGATE_PAYLOAD_BYTES", first)
    before = _counts(artifact_study.engine)
    refused = _preview(artifact_study, DOCUMENT, bindings)
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "template_budget_exceeded"
    assert detail["limit"] == "payload_bytes"
    assert detail["allowed"] == first
    assert detail["requested"] > first
    assert _counts(artifact_study.engine) == before

    monkeypatch.setattr(templates, "AGGREGATE_PAYLOAD_BYTES", first + items[2]["payload_bytes"])
    single = _preview(artifact_study, COMPARISON, _comparison_bindings(artifact_study))
    assert single.status_code == 200, single.text
    assert single.json()["items"][0]["payload_bytes"] == first


def _twin_comparison(monkeypatch):
    """Register a three-item template whose first two items read the same series twice."""
    base = next(entry for entry in starter_templates.TEMPLATES if entry.key == COMPARISON)
    comparison, narrative = base.items
    synthetic = starter_templates.StarterTemplate(
        key="twin-comparison:v1",
        version=1,
        title="Twin comparison",
        description="Two run comparisons and one narrative written against both.",
        mode="document",
        slots=base.slots,
        items=(
            comparison,
            starter_templates.TemplateItem(
                "second", comparison.kind, comparison.title, comparison.spec
            ),
            starter_templates.TemplateItem(
                narrative.item_key,
                narrative.kind,
                narrative.title,
                narrative.spec,
                cites=("comparison", "second"),
            ),
        ),
    )
    monkeypatch.setitem(starter_templates._BY_KEY, synthetic.key, synthetic)
    return synthetic.key


def test_a_later_item_over_the_allowance_prepares_none_of_the_template(series_study, monkeypatch):
    estimate = series_study.client.post(
        "/api/scientific-queries/estimate", json=_timeseries_spec(series_study)["query"]
    )
    assert estimate.status_code == 200, estimate.text
    projected = estimate.json()["series"]["projected_retained_points"]
    assert projected > 0

    key = _twin_comparison(monkeypatch)
    admitted = _preview(series_study, key, _comparison_bindings(series_study))
    assert admitted.status_code == 200, admitted.text
    assert [item["item_key"] for item in admitted.json()["items"]] == [
        "comparison",
        "second",
        "narrative",
    ]

    monkeypatch.setattr(templates, "AGGREGATE_RETAINED_POINTS", projected)
    prepared = _counted_preparation(monkeypatch)
    before = _counts(series_study.engine)
    refused = _preview(series_study, key, _comparison_bindings(series_study))
    assert prepared == []
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "template_budget_exceeded",
        "limit": "retained_points",
        "item_key": "second",
        "requested": 2 * projected,
        "allowed": projected,
    }
    assert _counts(series_study.engine) == before


def test_the_shared_deadline_refuses_the_whole_template(artifact_study, monkeypatch):
    monkeypatch.setattr(templates, "AGGREGATE_SECONDS", 0)
    prepared = _counted_preparation(monkeypatch)
    before = _counts(artifact_study.engine)
    refused = _preview(
        artifact_study,
        DOCUMENT,
        {
            **_comparison_bindings(artifact_study),
            "experiment_id": str(artifact_study.experiment_id),
        },
    )
    assert refused.status_code == 503, refused.text
    assert refused.json()["detail"] == {"code": "template_deadline_exceeded"}
    assert refused.headers["Retry-After"] == "1"
    assert refused.headers["Cache-Control"] == "private, no-store"
    assert prepared == []
    assert _counts(artifact_study.engine) == before


def test_a_refused_bounded_read_answers_the_refusal_not_an_internal_error(
    series_study, monkeypatch
):
    """A template prepares through the bounded services and refuses the way they do."""

    def refuse(*_args, **_kwargs):
        raise QueryRefused([QueryRefusal(limit="series_retained_points", requested=9, allowed=1)])

    monkeypatch.setattr(templates, "estimate_series", refuse)
    preview = _preview(series_study, COMPARISON, _comparison_bindings(series_study))
    monkeypatch.undo()
    assert preview.status_code == 422, preview.text
    assert preview.json()["detail"]["code"] == "scientific_query_refused"
    assert preview.json()["detail"]["refusals"] == [
        {"limit": "series_retained_points", "requested": 9, "allowed": 1}
    ]
    assert preview.headers["Cache-Control"] == "private, no-store"
