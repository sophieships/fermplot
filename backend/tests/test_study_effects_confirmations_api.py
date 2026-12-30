"""Held-out confirmation comparisons in the Effects read."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Run
from tests.analysis_plan_fixtures import (
    add_other_response,
    effects_artifact_spec,
    set_retained_peak,
    set_retained_quality,
)
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import attach_retained_source, retained_run
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import EMPTY, _revise
from tests.test_effects_artifact_api import _head, _invalidate

pytestmark = pytest.mark.integration


def _confirm(study, root, rows, *, block=None, replicate_group=None, replicate_kind=None):
    start = len(study.run_ids) + 1
    ids = []
    with Session(study.engine) as db:
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
        for index, (_, value) in enumerate(rows, start):
            run = retained_run(db, metric, name=f"Confirmation {index}")
            attach_retained_source(db, run, root, quota=False)
            set_retained_peak(db, run.id, value)
            ids.append(run.id)
        db.commit()
    study.write(
        "POST",
        "/runs",
        {
            "bindings": [
                {
                    "run_id": str(run_id),
                    "unit": {
                        "position": index,
                        "sample_role": "treatment",
                        "design_role": "validation",
                        "replicate_kind": replicate_kind
                        or ("grouped" if replicate_group else "independent"),
                        "replicate_group": replicate_group,
                        "block_label": block,
                    },
                }
                for index, run_id in enumerate(ids, start)
            ]
        },
    )
    units = study.client.get(study.root + "/design-units").json()["units"]
    factors = study.client.get(study.root + "/factors").json()["factors"]
    study.write(
        "PUT",
        "/conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": factor["id"],
                    "kind": "planned",
                    "value_numeric": value,
                }
                for unit in units
                if unit["position"] >= start
                for factor, value in zip(factors, rows[unit["position"] - start][0], strict=True)
                if value is not None
            ]
        },
    )
    study.refresh(ids)
    return ids


@pytest.mark.parametrize("study", [("box-behnken", "descriptive", "F")], indirect=True)
def test_confirmation_mean_uses_only_current_runs_and_judges_inclusive_limits(
    study, scalar_fixture
):
    response_id = _versions(study.client, study.experiment_id)["Peak"]["id"]
    saved = _revise(
        study.client,
        study.experiment_id,
        {**EMPTY, "response_limits": [{"response_id": response_id, "lower": 6.50, "upper": 6.62}]},
    )
    assert saved.status_code == 200, saved.text
    before = study.effects()["fit"]
    ids = _confirm(
        study,
        scalar_fixture.root,
        [
            (("3.1", "1.5", "6.05"), 6.50),
            (("3.1000000001", "1.5", "6.05"), 6.62),
            (("3.1", "1.5", "6.05"), 6.41),
        ],
    )

    fresh = study.effects()
    assert fresh["exclusions"]["validation"] == 3
    assert fresh["fit"]["residual_df"] == before["residual_df"]
    assert fresh["fit"]["residual_sd"] == before["residual_sd"]
    [group] = fresh["fit"]["confirmations"]
    assert group["block"] is None
    assert group["m"] == 3
    assert group["mean"] == pytest.approx(6.51)
    assert group["inside"] is True
    assert group["reason"] is None
    assert group["prediction"]["estimate"] == pytest.approx(6.537932, abs=1e-6)
    assert group["prediction"]["support"]["leverage"] == pytest.approx(0.745465, abs=1e-6)
    assert group["prediction"]["interval"] == pytest.approx([6.384703, 6.691161], abs=1e-6)
    runs = {run["run_id"]: run for run in group["runs"]}
    assert [runs[str(run_id)]["limits"][0]["verdict"] for run_id in ids] == ["pass", "pass", "fail"]

    with Session(study.engine) as db:
        db.get_one(Run, ids[-1]).data_revision += 1
        db.commit()

    stale = study.effects()
    assert stale["inputs_digest"] != fresh["inputs_digest"]
    [group] = stale["fit"]["confirmations"]
    assert group["m"] == 2
    assert group["mean"] == pytest.approx(6.56)
    assert group["prediction"]["interval"] == pytest.approx([6.373292, 6.702572], abs=1e-6)
    run = next(run for run in group["runs"] if run["run_id"] == str(ids[-1]))
    assert run["value"] is None
    assert run["limits"][0]["verdict"] == "unknown"

    with Session(study.engine) as db:
        for identity in ids[:2]:
            db.get_one(Run, identity).data_revision += 1
        db.commit()

    [group] = study.effects()["fit"]["confirmations"]
    assert (group["m"], group["units"], group["mean"], group["inside"]) == (0, 0, None, None)
    assert group["prediction"]["interval"] is None
    assert group["reason"] == "no_current_values"


@pytest.mark.reference
@pytest.mark.usefixtures("enable_effects_artifacts")
@pytest.mark.parametrize("study", [("blocked-composite", "descriptive", "E2")], indirect=True)
def test_confirmations_compare_each_block_and_keep_stale_and_missing_evidence(
    study, scalar_fixture
):
    point = ("1.95", "0.35")
    late, early, future = _confirm(
        study, scalar_fixture.root, [(point, 5.48), (point, 5.32), (point, 5.0)], block="late"
    )
    _invalidate(study, late)
    _invalidate(study, early)
    _invalidate(study, future)
    [planned] = study.effects()["fit"]["confirmations"]
    assert planned["block"] == "late"
    assert planned["prediction"]["estimate"] == pytest.approx(5.488452, abs=1e-6)
    assert planned["prediction"]["interval"] is None
    assert planned["inside"] is None
    assert planned["reason"] == "no_current_values"

    units = study.client.get(study.root + "/design-units").json()["units"]
    study.write(
        "PUT",
        "/design-units",
        {
            "units": [
                {"id": units[-2]["id"], "block_label": "early"},
                {"id": units[-1]["id"], "block_label": "future"},
            ]
        },
    )
    study.refresh([late, future])
    stale = study.effects()
    groups = {group["block"]: group for group in stale["fit"]["confirmations"]}
    assert groups.keys() == {"early", "late", "future"}
    group = groups["late"]
    assert (group["m"], group["units"], group["mean"]) == (1, 1, 5.48)
    assert group["inside"] is True
    assert group["prediction"]["interval"] == pytest.approx([5.326760, 5.650145], abs=1e-6)
    assert groups["early"]["reason"] == "no_current_values"
    assert groups["early"]["units"] == groups["early"]["m"] == 0
    assert groups["early"]["prediction"]["estimate"] == pytest.approx(4.671881, abs=1e-6)
    assert groups["early"]["prediction"]["interval"] is groups["early"]["inside"] is None
    assert groups["future"]["reason"] == "execution_block_not_fitted"
    assert groups["future"]["mean"] == 5.0
    assert groups["future"]["prediction"] is groups["future"]["inside"] is None
    assert {
        block: [(run["run_id"], run["value"]) for run in item["runs"]]
        for block, item in groups.items()
    } == {
        "late": [(str(late), 5.48)],
        "early": [(str(early), None)],
        "future": [(str(future), 5.0)],
    }

    artifact = _created_artifact(study, effects_artifact_spec(study))
    study.refresh([early])
    assert _head(study, artifact)["freshness"]["reasons"] == ["result_changed"]
    fresh = study.effects()
    assert fresh["inputs_digest"] != stale["inputs_digest"]
    current = {item["block"]: item for item in fresh["fit"]["confirmations"]}
    assert current["late"] == group
    assert current["future"] == groups["future"]
    observed = current["early"]
    assert (observed["m"], observed["units"], observed["mean"]) == (1, 1, 5.32)
    assert observed["prediction"]["estimate"] == pytest.approx(4.671881, abs=1e-6)
    assert observed["inside"] is False
    assert observed["reason"] is None

    with Session(study.engine) as db, db.begin():
        set_retained_quality(db, early, "bad")
        db.get_one(Run, early).data_revision += 1
    study.refresh([early])
    rows = study.client.get(study.root + "/matrix").json()["rows"]
    [cell] = next(row["cells"] for row in rows if row["id"] == str(early))
    assert (cell["freshness"], cell["scalar"]["outcome"]) == ("current", "missing")
    missing = study.effects()
    assert missing["inputs_digest"] != stale["inputs_digest"]
    assert missing["fit"]["confirmations"] == stale["fit"]["confirmations"]


@pytest.mark.usefixtures("enable_effects_artifacts")
@pytest.mark.parametrize("study", [("box-behnken", "maximize", "F")], indirect=True)
def test_a_confirmation_result_never_supplies_a_candidate_limits_unit(study, scalar_fixture):
    spec = effects_artifact_spec(study)
    other = add_other_response(study, study.experiment_id, primary=False)
    revised = _revise(
        study.client,
        study.experiment_id,
        {**EMPTY, "response_limits": [{"response_id": other, "upper": 8}]},
    )
    assert revised.status_code == 200, revised.text
    [confirmation] = _confirm(study, scalar_fixture.root, [(("3.1", "1.5", "6.05"), 6.5)])

    def read():
        result = study.client.get(
            study.root + "/effects", params={"response_ids": spec["response_id"]}
        )
        assert result.status_code == 200, result.text
        [response] = result.json()["responses"]
        [candidate] = response["fit"]["candidates"]
        return response, candidate["limits"][0]["unit"]

    saved, unit = read()
    assert unit is None
    artifact = _created_artifact(study, spec)

    study.refresh([confirmation], "Other response")
    assert read() == (saved, None)
    assert _head(study, artifact)["freshness"]["data_state"] == "fresh"

    study.refresh(study.run_ids[:1], "Other response")
    changed, unit = read()
    assert unit == changed["output_unit"]["symbol"]
    assert changed["inputs_digest"] != saved["inputs_digest"]
    assert _head(study, artifact)["freshness"]["reasons"] == ["result_changed"]
