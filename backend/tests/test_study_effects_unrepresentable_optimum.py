"""An objective whose optimum exceeds binary64 loses only its candidate."""

import math
from dataclasses import replace
from uuid import uuid4

import pytest

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.effects_artifacts import EffectsSpec
from app.schemas.prepared_study import PreparedSelection
from app.schemas.study_effects import EffectsFit, ResponseEffects
from app.schemas.study_effects_candidates import EffectsCandidateRefusal
from app.services.artifact_effects import LoadedEffectsArtifact, render_effects_artifact
from app.services.effects.fit.result import Scale
from app.services.effects.retained.captures import RevisionBatches, prepare_effects
from app.services.effects.retained.inputs import EffectsInputs, fit_effects
from app.services.effects.retained.prepared_design import ActiveFactor
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies
from tests.test_study_effects_candidates import _coding_author


@pytest.fixture
def steep_study(prepared_studies):
    """Maximize raw A and log B, whose optima are both at X = 0.5.

    At the optimum B's log mean is 1.125 times its value at X = 0 and 1. Each group gives a
    block, a strain, the amount added to A and the factor that multiplies B.
    """
    x = ActiveFactor(uuid4(), "X", 1, "numeric")
    strain = ActiveFactor(uuid4(), "Strain", 2, "categorical")
    a, b = (prepared_studies.response(label) for label in "AB")

    def load(*, high=(1e280, 1e280), limits, constrain=False, groups=((None, None, 0, 1),)):
        factors = (x, strain) if groups[0][1] is not None else (x,)
        study = prepared_studies.study(
            [a, b],
            [
                prepared_studies.run(
                    {
                        a.id: value + shift + (-1e-4 if rep == 0 else 1e-4),
                        b.id: log_value * multiplier,
                    },
                    {x.id: level} | ({strain.id: name} if name is not None else {}),
                    block_label=block,
                )
                for block, name, shift, multiplier in groups
                for rep, top in enumerate(high)
                for level, value, log_value in [
                    ("-1", -2.25, 1.0),
                    ("0", -0.25, top),
                    ("1", -0.25, top),
                ]
            ],
        )
        ids = {response.label: response.id for response in study.responses}
        return EffectsInputs(
            study=study,
            factors=factors,
            scales=prepared_studies.raw(study) | {b.id: prepared_studies.scale(Scale.LOG)},
            plan=replace(
                EFFECTS_PLAN,
                revision=2,
                factor_codings={x.id: ("number", _coding_author())},
                model="full_quadratic",
                response_limits={
                    ids[label]: AnalysisPlanResponseLimit(response_id=ids[label], upper=upper)
                    for label, upper in limits.items()
                },
                constrain_candidates=constrain,
            ),
            planned_units=(),
            unexecuted_units=(),
            unit_symbols={},
            control_levels={},
            response_ids=None,
        )

    return load


def _fits(inputs):
    """Fit the whole study and check that a filtered read of each response is identical."""
    responses = fit_effects(inputs).effects.responses
    for response in responses:
        assert response.outcome == "fitted"
        filtered = fit_effects(inputs.for_response(response.response_id)).effects
        assert filtered.responses == [response]
    return [response.fit for response in responses]


@pytest.mark.reference
def test_an_unrepresentable_optimum_keeps_the_rest_of_the_read(steep_study):
    inputs = steep_study(limits={"B": 2})
    a, b = _fits(inputs)
    [candidate] = a.candidates
    assert float(candidate.natural["X"]) == pytest.approx(0.5, abs=1e-12)
    assert candidate.prediction.estimate == pytest.approx(0, abs=1e-12)
    [limit] = candidate.limits
    assert (limit.verdict, limit.reason) == ("unknown", "prediction_out_of_bounds")
    assert a.candidate_refusal is None

    identity = inputs.study.responses[1].id
    evaluated = fit_effects(inputs).predictors[identity].evaluate({"X": 0.5})
    assert evaluated.estimate == pytest.approx(1.125 * 280 * math.log(10))
    assert evaluated.support["status"] == "untested"
    assert evaluated.support["leverage"] == pytest.approx(0.359375)
    assert evaluated.support["max_leverage"] == pytest.approx(0.5)
    assert b.candidate_refusal == EffectsCandidateRefusal(
        reason="prediction_out_of_bounds", response_labels=[], limited_response_ids=[identity]
    )

    # A prediction read skips this search, because B's own limit cannot change its digest.
    unsearched = fit_effects(inputs, purpose="prediction").effects.responses[1].fit
    assert unsearched is not None
    assert b.model_dump(exclude={"candidate_refusal", "fitted_grid"}) == unsearched.model_dump()


@pytest.mark.reference
@pytest.mark.parametrize(
    ("high", "estimate"), [((1e-289, 1e-289), None), ((2.3e-288, 2.53e-288), 5e-324)]
)
def test_log_underflow_withholds_only_the_minimum(steep_study, high, estimate):
    inputs = steep_study(high=high, limits={"B": 2})
    responses = inputs.study.responses
    responses[1] = responses[1].model_copy(update={"objective": ResponseObjective.MINIMIZE})
    a, b = _fits(inputs)
    [candidate] = a.candidates
    assert float(candidate.natural["X"]) == pytest.approx(0.5, abs=1e-12)
    [limit] = candidate.limits
    assert (limit.verdict, limit.reason) == ("unknown", "prediction_out_of_bounds")
    assert limit.prediction is limit.bounds is None
    assert not b.candidates
    assert b.candidate_refusal.reason == "prediction_out_of_bounds"
    assert b.fitted_grid.estimates[18] == estimate


@pytest.mark.reference
@pytest.mark.parametrize(
    ("upper", "reason"), [(1, "prediction_out_of_bounds"), (-5, "no_feasible_setting")]
)
def test_a_constrained_overflow_differs_from_an_infeasible_search(steep_study, upper, reason):
    inputs = steep_study(limits={"A": upper}, constrain=True)
    a, b = _fits(inputs)
    assert not b.candidates
    assert b.candidate_refusal == EffectsCandidateRefusal(
        reason=reason,
        response_labels=["A"],
        response_runs_per_unit=[(1, 1)],
        limited_response_ids=[inputs.study.responses[0].id],
    )
    if reason == "prediction_out_of_bounds":
        [candidate] = a.candidates
        assert candidate.limits[0].verdict == "pass"
        assert a.candidate_refusal is None


def test_a_limit_that_keeps_the_objective_representable_gives_candidates(steep_study):
    for fit in _fits(steep_study(high=(0.99e280, 1.01e280), limits={"B": 2}, constrain=True)):
        [candidate] = fit.candidates
        assert candidate.limits[0].verdict == "pass"
        assert fit.candidate_refusal is None


@pytest.mark.parametrize(
    ("limits", "constrain"), [({"B": 2}, False), ({"A": 1}, True), ({"A": 1, "B": 2}, False)]
)
def test_saved_and_prior_plan_outcomes_match_the_read(steep_study, limits, constrain):
    inputs = steep_study(limits=limits, constrain=constrain)
    read = fit_effects(inputs).effects
    assert prepare_effects(inputs).checked(inputs) == read
    ids = tuple(response.id for response in inputs.study.responses)
    batches = RevisionBatches({ids: replace(inputs, response_ids=ids)}, design_change=False)
    prior = batches.fit()[ids]
    assert not isinstance(prior, str)
    assert (prior.reads, prior.refusals) == ((read,), {})

    predicted = fit_effects(inputs, purpose="prediction").effects
    assert [item.inputs_digest for item in predicted.responses] == [
        item.inputs_digest for item in read.responses
    ]
    for response in read.responses:
        captured = response.model_dump_json()
        assert ResponseEffects.model_validate_json(captured).model_dump_json() == captured
        spec = EffectsSpec(
            kind="effects:v1",
            title="Effects",
            experiment_id=read.experiment_id,
            response_id=response.response_id,
        )
        selection = PreparedSelection(response_ids=[response.response_id])
        saved = inputs.for_response(response.response_id)
        payload, _, _, _ = render_effects_artifact(LoadedEffectsArtifact(spec, selection, saved))
        assert payload["response"] == response.model_dump(mode="json")


BLOCKS = (("early", None, 0, 1e-100), ("late", None, 0, 1), ("cold", None, 10, 1))


@pytest.mark.parametrize(
    ("groups", "reason"),
    [
        (BLOCKS, "prediction_out_of_bounds"),
        ((*BLOCKS, (None, None, 0, 1)), "execution_block_required"),
    ],
)
def test_each_block_reports_its_own_search_outcome(steep_study, groups, reason):
    a, b = _fits(steep_study(limits={"A": 1}, constrain=True, groups=groups))
    assert [candidate.prediction.block for candidate in a.candidates] == ["early", "late"]
    assert a.candidate_refusal.blocks == ["cold"]
    assert not a.candidate_refusal.out_of_bounds_blocks

    [candidate] = b.candidates
    assert candidate.prediction.block == "early"
    assert b.candidate_refusal.reason == reason
    assert b.candidate_refusal.blocks == ["cold"]
    assert b.candidate_refusal.out_of_bounds_blocks == ["late"]


def test_a_representable_categorical_combination_keeps_its_candidate(steep_study):
    groups = ((None, "M", 0, 1e-100), (None, "N", 0, 1))
    a, b = _fits(steep_study(limits={"A": 1}, groups=groups))
    assert {candidate.coded["Strain"] for candidate in a.candidates} == {"M", "N"}
    [candidate] = b.candidates
    assert candidate.coded["Strain"] == "M"
    assert b.candidate_refusal.model_dump(mode="json", exclude={"limited_response_ids"}) == {
        "reason": "prediction_out_of_bounds",
        "response_labels": [],
    }


@pytest.mark.reference
@pytest.mark.parametrize(
    ("high", "mean_is_finite", "reported"),
    [
        ((1e274, 1e274), True, True),
        ((1.01e274, 1.01e274), False, False),
        ((0.99e274, 1.01e274), True, False),
    ],
)
def test_the_log_boundary_includes_the_interval(steep_study, high, mean_is_finite, reported):
    inputs = steep_study(high=high, limits={"A": 1})
    _, b = _fits(inputs)
    assert isinstance(b, EffectsFit)
    predictor = fit_effects(inputs).predictors[inputs.study.responses[1].id]
    log_mean = predictor.evaluate({"X": 0.5}).estimate
    assert (log_mean < math.log(math.nextafter(math.inf, 0))) is mean_is_finite
    if reported:
        [candidate] = b.candidates
        assert candidate.prediction.estimate == pytest.approx(10**308.25)
        assert b.candidate_refusal is None
    else:
        assert not b.candidates
        assert b.candidate_refusal is not None
        assert b.candidate_refusal.reason == "prediction_out_of_bounds"
