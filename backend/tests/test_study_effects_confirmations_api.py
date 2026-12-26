"""Held-out confirmation comparisons in the Effects read."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementNormalized, MeasurementType, Run, Unit
from tests.analysis_plan_fixtures import (
    add_other_response,
    effects_artifact_spec,
    refresh_effects_reference,
    set_retained_peak,
)
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact
from tests.channel_eligibility_fixtures import rewrite_run_channels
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


@pytest.mark.parametrize("study", ["box-behnken"], indirect=True)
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
    refresh_effects_reference(study, "F")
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


@pytest.mark.parametrize("study", ["blocked-composite"], indirect=True)
def test_grouped_confirmations_use_the_declared_fitted_block_and_one_new_unit(
    study, scalar_fixture
):
    refresh_effects_reference(study, "E2")
    _confirm(
        study,
        scalar_fixture.root,
        [(("1.95", "0.35"), 5.25), (("1.95", "0.35"), 5.35)],
        block="late",
        replicate_group="Same preparation",
    )

    [group] = study.effects()["fit"]["confirmations"]
    assert group["block"] == "late"
    assert group["m"] == 2
    assert group["units"] == 1
    assert group["grouped_units"] is True
    assert group["mean"] == pytest.approx(5.30)
    assert group["prediction"]["estimate"] == pytest.approx(5.488452, abs=1e-6)
    assert group["prediction"]["support"]["leverage"] == pytest.approx(0.2380952381)
    assert group["inside"] is False


@pytest.mark.reference
@pytest.mark.parametrize("study", ["blocked-composite"], indirect=True)
@pytest.mark.parametrize("block", ["future", None])
def test_unfitted_confirmation_block_keeps_observed_limits(study, scalar_fixture, block):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    saved = _revise(
        study.client,
        study.experiment_id,
        {**EMPTY, "response_limits": [{"response_id": peak, "upper": 5.3}]},
    )
    assert saved.status_code == 200, saved.text
    refresh_effects_reference(study, "E2")
    _confirm(study, scalar_fixture.root, [(("1.95", "0.35"), 5.3)], block=block)

    [group] = study.effects()["fit"]["confirmations"]
    assert group["block"] == block
    assert group["m"] == group["units"] == 1
    assert group["mean"] == group["runs"][0]["value"] == 5.3
    assert group["runs"][0]["limits"][0]["verdict"] == "pass"
    assert group["prediction"] is group["inside"] is None
    assert group["reason"] == "execution_block_not_fitted"


@pytest.mark.reference
def test_unlabeled_confirmation_cannot_use_the_sole_named_fit_block(study, scalar_fixture):
    units = study.client.get(study.root + "/design-units").json()["units"]
    study.write(
        "PUT",
        "/design-units",
        {"units": [{"id": unit["id"], "block_label": "early"} for unit in units]},
    )
    study.refresh(study.run_ids)
    _confirm(study, scalar_fixture.root, [(("2",), 4)])
    [group] = study.effects()["fit"]["confirmations"]
    assert group["mean"] == 4
    assert group["prediction"] is group["inside"] is None
    assert group["reason"] == "execution_block_not_fitted"


@pytest.mark.reference
@pytest.mark.usefixtures("enable_effects_artifacts")
@pytest.mark.parametrize("study", ["blocked-composite"], indirect=True)
def test_confirmations_compare_each_block_and_keep_stale_and_missing_evidence(
    study, scalar_fixture
):
    refresh_effects_reference(study, "E2")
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
        for reading in db.scalars(select(Measurement).where(Measurement.run_id == early)):
            reading.quality = "bad"
            db.get_one(MeasurementNormalized, reading.normalized_measurement_id).quality = "bad"
        rewrite_run_channels(db, early)
        db.get_one(Run, early).data_revision += 1
    study.refresh([early])
    rows = study.client.get(study.root + "/matrix").json()["rows"]
    [cell] = next(row["cells"] for row in rows if row["id"] == str(early))
    assert (cell["freshness"], cell["scalar"]["outcome"]) == ("current", "missing")
    missing = study.effects()
    assert missing["inputs_digest"] != stale["inputs_digest"]
    assert missing["fit"]["confirmations"] == stale["fit"]["confirmations"]


@pytest.mark.usefixtures("enable_effects_artifacts")
@pytest.mark.parametrize("study", ["box-behnken"], indirect=True)
def test_only_a_compared_runs_result_changes_the_digest_and_saved_effects(study, scalar_fixture):
    refresh_effects_reference(study, "F")
    compared, incomplete = _confirm(
        study,
        scalar_fixture.root,
        [(("3.1", "1.5", "6.05"), 6.5), (("3.1", "1.5", None), 6.5)],
    )
    saved = study.effects()
    [group] = saved["fit"]["confirmations"]
    assert [run["run_id"] for run in group["runs"]] == [str(compared)]
    artifact = _created_artifact(study, effects_artifact_spec(study))

    def recalculate(run_id):
        with Session(study.engine) as db, db.begin():
            set_retained_peak(db, run_id, 6.4)
            db.get_one(Run, run_id).data_revision += 1
        study.refresh([run_id])
        return study.effects()["inputs_digest"], _head(study, artifact)["freshness"]

    digest, freshness = recalculate(incomplete)
    assert digest == saved["inputs_digest"]
    assert freshness["data_state"] == "fresh"

    digest, freshness = recalculate(compared)
    assert digest != saved["inputs_digest"]
    assert "result_changed" in freshness["reasons"]


@pytest.mark.usefixtures("enable_effects_artifacts")
@pytest.mark.parametrize("study", [("box-behnken", "maximize")], indirect=True)
def test_a_confirmation_result_never_supplies_a_candidate_limits_unit(study, scalar_fixture):
    spec = effects_artifact_spec(study)
    other = add_other_response(study, study.experiment_id, primary=False)
    revised = _revise(
        study.client,
        study.experiment_id,
        {**EMPTY, "response_limits": [{"response_id": other, "upper": 8}]},
    )
    assert revised.status_code == 200, revised.text
    refresh_effects_reference(study, "F")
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


@pytest.mark.parametrize("study", ["box-behnken"], indirect=True)
def test_confirmation_with_a_different_factor_unit_has_no_prediction(study, scalar_fixture):
    refresh_effects_reference(study, "F")
    factor = study.client.get(study.root + "/factors").json()["factors"][0]
    with Session(study.engine) as db:
        grams_per_liter = db.scalar(select(Unit.id).where(Unit.symbol == "g/L"))
    assert grams_per_liter is not None
    study.write(
        "PUT",
        "/factors",
        {
            "factors": [
                {"id": factor["id"], "unit_id": str(grams_per_liter), "dimensionless": False}
            ]
        },
    )
    _confirm(
        study,
        scalar_fixture.root,
        [(("3.1", "1.5", "6.05"), value) for value in (6.50, 6.62, 6.41)],
    )

    response = study.effects()
    assert response["outcome"] == "fitted"
    [group] = response["fit"]["confirmations"]
    assert group["natural"]["A"] == "3.1"
    assert "A" not in group["coded"]
    assert group["m"] == 3
    assert group["mean"] == pytest.approx(6.51)
    assert (group["prediction"], group["inside"], group["reason"]) == (
        None,
        None,
        "factor_units_differ",
    )


@pytest.mark.parametrize("study", ["box-behnken"], indirect=True)
def test_unspecified_confirmation_runs_have_no_independent_unit_count(study, scalar_fixture):
    refresh_effects_reference(study, "F")
    _confirm(
        study,
        scalar_fixture.root,
        [(("3.1", "1.5", "6.05"), value) for value in (6.28, 6.37, 6.46)],
        replicate_kind="unspecified",
    )

    [group] = study.effects()["fit"]["confirmations"]
    assert group["m"] == 3
    assert group["units"] is None
    assert group["prediction"]["estimate"] == pytest.approx(6.537932, abs=1e-6)
    assert group["prediction"]["interval"] is None
    assert group["inside"] is None
    assert group["reason"] == "undeclared_replicates"


@pytest.mark.parametrize("conflict", ["settings", "blocks", "whole plots", "fit"])
def test_inconsistent_replication_withholds_intervals(study, scalar_fixture, conflict):
    study.refresh(study.run_ids)
    preparation = "Same preparation"
    if conflict == "fit":
        unit = study.client.get(study.root + "/design-units").json()["units"][0]
        study.write(
            "PUT",
            "/design-units",
            {
                "units": [
                    {"id": unit["id"], "replicate_kind": "grouped", "replicate_group": preparation}
                ]
            },
        )
    _confirm(
        study,
        scalar_fixture.root,
        [(("2",), 4), (("10" if conflict == "settings" else "2",), 3)],
        replicate_group=preparation,
    )
    if conflict in ("blocks", "whole plots"):
        field = "block_label" if conflict == "blocks" else "whole_plot_label"
        shared = study.effects()
        assert [group["reason"] for group in shared["fit"]["confirmations"]] == [None]
        units = study.client.get(study.root + "/design-units").json()["units"]
        study.write("PUT", "/design-units", {"units": [{"id": units[-1]["id"], field: "late"}]})
        assert study.effects()["inputs_digest"] != shared["inputs_digest"]

    groups = study.effects()["fit"]["confirmations"]
    assert len(groups) == (1 if conflict in ("whole plots", "fit") else 2)
    for group in groups:
        if group["block"] == "late":
            assert group["prediction"] is None
        else:
            assert group["prediction"]["interval"] is None
        assert group["units"] is None
        assert group["inside"] is None
        assert group["reason"] == "replicate_group_inconsistent"


@pytest.mark.parametrize("study", ["log"], indirect=True)
def test_log_confirmation_keeps_the_point_estimate_when_an_endpoint_overflows(
    study, scalar_fixture
):
    with Session(study.engine) as db:
        for run_id, value in zip(study.run_ids, (1.5, 6, 1.5, 6), strict=True):
            set_retained_peak(db, run_id, value)
        db.commit()
    study.refresh(study.run_ids)
    _confirm(study, scalar_fixture.root, [(("1000000",), 4)])

    [group] = study.effects()["fit"]["confirmations"]
    assert group["prediction"]["estimate"] == pytest.approx(3)
    assert group["prediction"]["support"]["status"] == "outside_range"
    assert group["prediction"]["interval"] is None
    assert group["inside"] is None
    assert group["reason"] == "prediction_out_of_bounds"
