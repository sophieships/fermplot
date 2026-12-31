"""One published experiment, from stored readings to the Effects response and its saved copies.

``battery-life-experiment.json`` holds the readings and the printed results. The expected
numbers come only from that file. ``study-effects.json`` is the whole response, which the
frontend renders in ``study-results-effects-published.test.tsx``. Regenerate it with::

    make test-integration GOLDEN_UPDATE=1 TEST_PATHS=tests/test_study_effects_published_example.py

The response must match the printed results before it is written. One test builds the study
and the other restores a copy of it, so both ways of preparing a study must give this file.
"""

import json
import re
from copy import deepcopy
from pathlib import Path
from statistics import fmean

import pytest

from tests.analysis_plan_fixtures import (
    BATTERY_LIFE,
    StudyCase,
    _build_study,
    effects_artifact_spec,
    refresh_effects_values,
)
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact, _detail
from tests.report_publication_fixtures import _add_board, _pin, _place, _published
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_effects_captures_api import _capture_path

EXAMPLE = StudyCase(
    "battery-life",
    values=tuple(
        reading for cell in BATTERY_LIFE["design"]["cells"] for reading in cell["readings"]
    ),
)
PUBLISHED = BATTERY_LIFE["published"]
GOLDEN = Path(__file__).resolve().parents[2] / "docs/contracts/fixtures/golden/study-effects.json"
UPDATE = f"test-integration GOLDEN_UPDATE=1 TEST_PATHS=tests/{Path(__file__).name}"
IDENTITY = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{64}")

pytestmark = [pytest.mark.integration, pytest.mark.reference]


def _printed(value, published):
    """Return ``value`` as the publication prints it: to as many decimals, or below a bound."""
    if published.startswith("<"):
        return published if value < float(published[1:]) else str(value)
    return f"{value:.{len(published.partition('.')[2])}f}"


def _assert_published(response):
    assert response["outcome"] == "fitted", response
    fit = response["fit"]
    residual = PUBLISHED["residual"]
    assert {
        "terms": [
            {
                "factors": term["factors"],
                "sum_of_squares": _printed(term["sum_of_squares"], printed["sum_of_squares"]),
                "df": term["numerator_df"],
                "f_statistic": _printed(term["f_statistic"], printed["f_statistic"]),
                "p_value": _printed(term["p_value"], printed["p_value"]),
            }
            for term, printed in zip(fit["terms"], PUBLISHED["terms"], strict=True)
        ],
        "residual": {
            "sum_of_squares": _printed(fit["residual_sum_of_squares"], residual["sum_of_squares"]),
            "df": fit["residual_df"],
            "mean_square": _printed(fit["residual_sd"] ** 2, residual["mean_square"]),
            "standard_deviation": _printed(fit["residual_sd"], residual["standard_deviation"]),
        },
        "cell_means": [
            {"levels": cell["levels"], "mean": _printed(cell["estimate"], printed["mean"])}
            for cell, printed in zip(fit["cells"], PUBLISHED["cell_means"], strict=True)
        ],
    } == PUBLISHED
    assert {term["denominator_df"] for term in fit["terms"]} == {residual["df"]}
    # The printed means round to two decimals; the readings give them exactly.
    assert [cell["estimate"] for cell in fit["cells"]] == pytest.approx(
        [fmean(cell["readings"]) for cell in BATTERY_LIFE["design"]["cells"]]
    )
    assert [cell["units"] for cell in fit["cells"]] == [
        len(cell["readings"]) for cell in BATTERY_LIFE["design"]["cells"]
    ]
    assert all(term["resolved"] for term in fit["terms"])


def _rounded(value):
    # Linux and macOS builds of BLAS differ in the last figures of a fit.
    if isinstance(value, float):
        return float(f"{value:.9g}")
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    return [_rounded(item) for item in value] if isinstance(value, list) else value


def _golden_text(body):
    """Render the response with units in name order and each generated identity numbered."""
    body = deepcopy(body)
    for response in body["responses"]:
        fit = response["fit"]
        names = {unit["unit_id"]: unit["unit_name"] for unit in fit["units"]}
        for key in ("units", "design_points"):
            fit[key].sort(key=lambda item: names[item["unit_id"]])
    seen = {}

    def number(match):
        ordinal = seen.setdefault(match[0], len(seen) + 1)
        if "-" in match[0]:
            return f"00000000-0000-4000-8000-{ordinal:012d}"
        return f"{ordinal:064d}"

    return IDENTITY.sub(number, json.dumps(_rounded(body), indent=2, ensure_ascii=False)) + "\n"


def _get(study, path):
    answer = study.client.get(path)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _checked_response(study, golden):
    body = _get(study, study.root + "/effects")
    (response,) = body["responses"]
    _assert_published(response)
    golden(GOLDEN, _golden_text(body), UPDATE)
    return response


def test_a_new_study_reads_back_the_published_results(scalar_fixture, api_client, golden):
    client = api_client(principal=scalar_fixture.actor)
    study = _build_study(scalar_fixture, client, EXAMPLE.variant, EXAMPLE.objective)
    refresh_effects_values(study, EXAMPLE.values)

    _checked_response(study, golden)


@pytest.mark.parametrize("study", [EXAMPLE], indirect=True)
def test_every_saved_copy_keeps_the_published_results(
    study, golden, enable_effects_artifacts, monkeypatch
):
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    live = _checked_response(study, golden)

    artifact = _detail(study, _created_artifact(study, effects_artifact_spec(study)))
    head = artifact["head_materialization"]
    capture = _get(study, _capture_path(study, head["payload"]["capture_id"]))
    _add_board(study.engine)
    items = [_pin("effects", artifact["artifact"], head)]
    _place(study, items)
    publication = _published(study, items).json()["result"]["id"]
    report = _get(study, f"/api/report-publications/{publication}")
    (item,) = report["manifest"]["items"]

    for saved in (head["payload"], capture, item["payload"]):
        _assert_published(saved["response"])
        assert saved["response"] == live
