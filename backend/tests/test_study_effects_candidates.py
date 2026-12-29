"""Candidate predictions across fitted responses in the Effects read."""

import json
import math
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from itertools import product
from uuid import UUID, uuid4

import pytest

from app.core.response_objective import ResponseObjective
from app.kernel.refusals import Refusal
from app.schemas.analysis_choice_records import PersonOrigin
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.effects_artifacts import EffectsSpec
from app.schemas.prepared_study import PreparedSelection
from app.schemas.study_effects import EffectsFit
from app.schemas.study_effects_equipment import EquipmentSettingRequest
from app.schemas.study_effects_prediction import EffectsPredictionRead
from app.schemas.study_effects_screening import EffectsScreeningFit
from app.services.artifact_effects import LoadedEffectsArtifact, render_effects_artifact
from app.services.effects.fit.equipment import check_equipment_setting
from app.services.effects.fit.model import fit_study_effects
from app.services.effects.fit.optimum import ResponseConstraint
from app.services.effects.fit.prediction_read import named_prediction
from app.services.effects.fit.predictions import limit_verdict
from app.services.effects.fit.result import Scale
from app.services.effects.retained import read as study_effects_read
from app.services.effects.retained.inputs import EffectsInputs, fit_effects
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from scripts.effects_reference.designs import box_behnken
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies
from tests.test_study_effects_reference import _fixture
from tests.test_study_effects_screening import lenth_example_iv as lenth_example_iv


def test_each_prediction_describes_the_values_used_by_its_own_fit(prepared_studies):
    factors = [ActiveFactor(uuid4(), name, i, "numeric") for i, name in enumerate("ABC", 1)]
    target, limit, partial = [prepared_studies.response(name) for name in ("A1", "A2", "A3")]
    runs = [
        prepared_studies.run(
            {
                target.id: None if run else 8.0 - a * a - b * b - c * c,
                limit.id: None if i == 0 and run >= 2 else 2.0 + i / 10 + run,
                partial.id: None if run and i == 0 else 3.0 + b + run,
            },
            {f.id: str(v) for f, v in zip(factors, (a, b, c), strict=True)},
            block_label=None,
            design_role="factorial" if i < 12 else "center_point",
            replicate_kind="grouped",
            replicate_group=f"Preparation {i}",
        )
        for i, (a, b, c) in enumerate(box_behnken())
        for run in range(6)
    ]
    study = prepared_studies.study([target, limit, partial], runs)
    plan = replace(
        EFFECTS_PLAN,
        response_limits={
            limit.id: AnalysisPlanResponseLimit(response_id=limit.id, lower=2, upper=2.01),
            partial.id: AnalysisPlanResponseLimit(response_id=partial.id, upper=10),
        },
    )
    read, predictors, _ = study_effects(
        study, factors, prepared_studies.raw(study), plan, response_ids=[target.id]
    )
    [response] = read.responses
    [candidate] = response.model_dump(mode="json")["fit"]["candidates"]
    assert candidate["prediction"]["runs_per_unit"] == [1, 1]
    assert [row["prediction"]["runs_per_unit"] for row in candidate["limits"]] == [[2, 6], [1, 6]]
    point = named_prediction(
        response,
        predictors[target.id],
        None,
        read.factor_ids,
        [f"{factor.id}:0" for factor in factors],
        None,
    )
    assert point.prediction is not None and point.prediction.runs_per_unit == (1, 1)
    original = point.model_dump_json(exclude={"prediction": {"runs_per_unit"}})
    restored = EffectsPredictionRead.model_validate_json(original)
    assert restored.model_dump(mode="json") == json.loads(original)

    constrained, _, _ = study_effects(
        study,
        factors,
        prepared_studies.raw(study),
        replace(plan, constrain_candidates=True),
        response_ids=[target.id],
    )
    refusal = constrained.responses[0].model_dump(mode="json")["fit"]["candidate_refusal"]
    assert refusal["response_labels"] == ["A2"]
    assert refusal["response_runs_per_unit"] == [[2, 6]]


@pytest.fixture
def read_box(prepared_studies):
    fixture = _fixture("F")["inputs"]
    factors = [ActiveFactor(uuid4(), factor["name"], 1, "numeric") for factor in fixture["factors"]]

    def read(acetate, *, objective=ResponseObjective.MAXIMIZE, constrain=False):
        yield_response = prepared_studies.response("Yield").model_copy(
            update={"objective": objective}
        )
        limited = prepared_studies.response("Acetate").model_copy(
            update={"objective": ResponseObjective.DESCRIPTIVE}
        )
        study = prepared_studies.study(
            [yield_response, limited],
            [
                prepared_studies.run(
                    {yield_response.id: row["response"], limited.id: value},
                    {
                        factor.id: level
                        for factor, level in zip(factors, row["levels"], strict=True)
                    },
                    design_role=(
                        "center_point" if row["levels"] == ["1.95", "0.35", "3.75"] else "factorial"
                    ),
                )
                for row, value in zip(fixture["units"], acetate, strict=True)
            ],
        )
        limits = {limited.id: AnalysisPlanResponseLimit(response_id=limited.id, upper=2)}
        effects, _, _ = study_effects(
            study,
            factors,
            prepared_studies.raw(study),
            replace(EFFECTS_PLAN, response_limits=limits, constrain_candidates=constrain),
        )
        return effects.model_dump(mode="json")["responses"]

    return read


@pytest.fixture
def constrained_fit(prepared_studies):
    factors = [ActiveFactor(uuid4(), name, i, "numeric") for i, name in enumerate("ABC", 1)]
    primary = prepared_studies.response("Yield")
    other = prepared_studies.response("Acetate").model_copy(
        update={"objective": ResponseObjective.DESCRIPTIVE, "is_primary": False, "position": 2}
    )

    def read(
        *,
        upper,
        lower=None,
        scale=Scale.RAW,
        yield_cap=None,
        reverse=False,
        multiplier=1.0,
        shift=0.0,
    ):
        def convert(value):
            return value * multiplier + shift

        runs = []
        for i, (a, b, c) in enumerate(box_behnken()):
            y_noise = (-1e-6, 0.0, 1e-6)[i - 12] if i >= 12 else 0.0
            y = 5 - 2 * a + b + c + a * b + y_noise
            z = 3 + a + b + c if i < 12 else (2.9, 3.0, 3.1)[i - 12]
            runs.append(
                prepared_studies.run(
                    {
                        primary.id: float(y),
                        other.id: convert(math.exp(z) if scale is Scale.LOG else float(z)),
                    },
                    {f.id: str(v) for f, v in zip(factors, (a, b, c), strict=True)},
                    design_role="factorial" if i < 12 else "center_point",
                    id=UUID(int=15 - i if reverse else i + 1),
                )
            )
        study = prepared_studies.study([primary, other], runs)
        scales = prepared_studies.raw(study) | {other.id: prepared_studies.scale(scale)}
        limits = {
            other.id: AnalysisPlanResponseLimit(
                response_id=other.id,
                lower=None if lower is None else convert(lower),
                upper=convert(upper),
            )
        }
        if yield_cap is not None:
            limits[primary.id] = AnalysisPlanResponseLimit(response_id=primary.id, upper=yield_cap)
        plan = replace(EFFECTS_PLAN, response_limits=limits, constrain_candidates=True)
        result, predictors, _ = study_effects(study, factors, scales, plan)

        def predict(natural):
            setting = [f"{f.id}:{natural[f.name]}" for f in factors]
            return [
                named_prediction(
                    response,
                    predictors[response.response_id],
                    limits.get(response.response_id),
                    result.factor_ids,
                    setting,
                    None,
                )
                for response in result.responses
            ]

        return result.responses[0].fit, predict

    return read


@pytest.mark.reference
@pytest.mark.parametrize(("multiplier", "shift"), [(1.0, 0), (1e-12, 0), (1e9, 0), (1, 1e6)])
@pytest.mark.parametrize("reverse", [False, True])
def test_search_matches_r_at_the_leverage_boundary(constrained_fit, reverse, multiplier, shift):
    """Match R 4.4.2 on a constrained Box-Behnken surface (acetate upper bound 0.64).

    R 4.4.2 derivation (boundary yield 5.985182477 at h = 0.75; 1-digit rounding upper
    0.667107841 at h = 0.719343750; 2-digit upper 0.638654489 at h = 0.751317418;
    min two-sided width 0.335819405):

        d <- subset(expand.grid(A=-1:1,B=-1:1,C=-1:1), A^2+B^2+C^2==2)
        d <- rbind(d, data.frame(A=rep(0,3),B=0,C=0))
        y <- lm(5 - 2*A + B + C + A*B ~ (A+B+C)^2 + I(A^2)+I(B^2)+I(C^2), d)
        z <- update(y, 3+A+B+C+c(rep(0,12),-.1,0,.1) ~ .)
        V <- solve(crossprod(model.matrix(z)))
        h <- function(a,b,c) { u <- c(1,a,b,c,a*a,b*b,c*c,a*b,a*c,b*c); drop(u %*% V %*% u) }
        m <- max(hatvalues(z))
        s <- .64-3-qt(.95,df.residual(z))*sigma(z)*sqrt(1+m)
        bc <- function(a) { b <- uniroot(function(b) h(a,b,s-a-b)-m, c(-1,(s-a)/2), tol=1e-13)$root; c(a,b,s-a-b) }
        yield <- function(p) predict(y, data.frame(A=p[1],B=p[2],C=p[3]))
        a <- optimize(function(a) yield(bc(a)), c(-.9198,-.91), maximum=T, tol=1e-11)$maximum
        p <- bc(a)
        check <- function(p) c(p, estimate=yield(p), h=h(p[1],p[2],p[3]),
            predict(z, data.frame(A=p[1],B=p[2],C=p[3]), interval="prediction", level=.90))
        print(rbind(check(p), check(round(p,1)), check(round(p,2)), check(round(p,3))))
    """
    fit, _ = constrained_fit(upper=0.64, reverse=reverse, multiplier=multiplier, shift=shift)
    [candidate] = fit.candidates
    [limit] = candidate.limits

    assert tuple(candidate.coded.values()) == pytest.approx(
        (-0.919471848, -0.821512892, -0.787606303), abs=1e-6
    )
    assert candidate.prediction.estimate == pytest.approx(5.985182477, abs=1e-6)
    assert candidate.prediction.support.leverage == pytest.approx(0.75)
    assert candidate.prediction.support.status == "untested"
    assert limit.prediction.support.status == "untested"
    assert limit.verdict == "pass"
    assert (limit.bounds[0] - shift) / multiplier == pytest.approx(0.302817915)
    assert limit.bounds[1] < 0.64 * multiplier + shift


@pytest.mark.reference
@pytest.mark.parametrize(
    ("digits", "support", "leverage", "verdict", "upper"),
    [
        (1, "untested", 0.71934375, "unknown", 0.667107841),
        (2, "hidden_extrapolation", 0.751317418, "pass", 0.638654489),
    ],
)
def test_rounded_setting_rechecks_support_and_each_limit_against_r(
    constrained_fit, digits, support, leverage, verdict, upper
):
    fit, predict = constrained_fit(upper=0.64, yield_cap=6)
    [candidate] = fit.candidates
    assert all(limit.verdict == "pass" for limit in candidate.limits)
    rounded = {key: round(value, digits) for key, value in candidate.natural.items()}
    primary, acetate = predict(rounded)
    for result in (primary, acetate):
        assert result.prediction.support.status == support
        assert result.prediction.support.leverage == pytest.approx(leverage)
    assert primary.limit.verdict == "pass"
    assert acetate.limit.verdict == verdict
    assert acetate.limit.bounds[1] == pytest.approx(upper)


@pytest.mark.reference
@pytest.mark.parametrize("multiplier", [1e-9, 1.0, 1e9])
def test_search_enforces_a_log_range_and_a_separate_objective_limit(constrained_fit, multiplier):
    fit, _ = constrained_fit(
        lower=1.22, upper=2.05, scale=Scale.LOG, yield_cap=5.82, multiplier=multiplier
    )
    [candidate] = fit.candidates
    acetate, yield_limit = candidate.limits

    assert 5.81999 < candidate.prediction.estimate < 5.82
    assert acetate.verdict == yield_limit.verdict == "pass"
    assert 1.22 * multiplier < acetate.bounds[0] < acetate.bounds[1] < 2.05 * multiplier


@pytest.mark.reference
@pytest.mark.parametrize(("scale", "low", "high"), [(Scale.RAW, 2.835, 3.165), (Scale.LOG, 18, 22)])
def test_range_narrower_than_one_run_noise_has_a_specific_refusal(
    constrained_fit, scale, low, high
):
    fit, _ = constrained_fit(lower=low, upper=high, scale=scale, yield_cap=8)
    assert not fit.candidates
    assert fit.candidate_refusal.reason == "prediction_interval_too_wide"
    assert fit.candidate_refusal.response_labels == ["Acetate"]


def test_empty_search_with_a_wider_range_reports_only_the_search_result(constrained_fit):
    fit, _ = constrained_fit(lower=0.45, upper=0.8)
    assert not fit.candidates
    assert fit.candidate_refusal.reason == "no_feasible_setting"


@pytest.fixture
def blocked_fit(prepared_studies):
    factors = [ActiveFactor(uuid4(), name, i, "numeric") for i, name in enumerate("ABC", 1)]
    primary = prepared_studies.response("Yield")
    other = prepared_studies.response("Acetate").model_copy(
        update={"objective": ResponseObjective.DESCRIPTIVE, "is_primary": False, "position": 2}
    )

    def read(
        *, upper=2.246, scale=Scale.RAW, multiplier=1, constrain=True, missing=None, first="early"
    ):
        def reported(value):
            return math.exp(value) if scale is Scale.LOG else float(value * multiplier)

        runs = []
        for block, shift in [(first, 0), ("late", 0.5)]:
            for i, (a, b, c) in enumerate(box_behnken()):
                omit = (missing == "late" and block == "late") or (missing == "high" and a == 1)
                z_noise = (-1e-7, 0.0, 1e-7)[i - 12] if i >= 12 else 0.0
                runs.append(
                    prepared_studies.run(
                        {
                            primary.id: float(8 + shift - (a - 0.65) ** 2 - b**2 - c**2),
                            other.id: None if omit else reported(2 + shift + a + z_noise),
                        },
                        {f.id: str(v) for f, v in zip(factors, (a, b, c), strict=True)},
                        design_role="factorial" if i < 12 else "center_point",
                        block_label=block,
                        id=UUID(int=len(runs) + 1),
                    )
                )
        study = prepared_studies.study([primary, other], runs)
        scales = prepared_studies.raw(study) | {other.id: prepared_studies.scale(scale)}
        limit = AnalysisPlanResponseLimit(response_id=other.id, upper=reported(upper))
        plan = replace(
            EFFECTS_PLAN, response_limits={other.id: limit}, constrain_candidates=constrain
        )
        effects, predictors, _ = study_effects(study, factors, scales, plan)

        def rounded(candidate):
            return named_prediction(
                effects.responses[1],
                predictors[other.id],
                limit,
                effects.factor_ids,
                [
                    f"{key}:{candidate.natural[name]:.2f}"
                    for name, key in effects.factor_ids.items()
                ],
                candidate.prediction.block,
            )

        return effects.responses[0].fit, rounded

    return read


@pytest.mark.reference
@pytest.mark.parametrize(
    ("scale", "multiplier"), [(Scale.RAW, 1), (Scale.RAW, 1e-12), (Scale.LOG, 1)]
)
def test_constrained_blocks_recheck_the_returned_setting_on_the_response_scale(
    blocked_fit, scale, multiplier
):
    fit, rounded = blocked_fit(scale=scale, multiplier=multiplier)
    early, late = fit.candidates
    for candidate, block, boundary in [(early, "early", 0.246), (late, "late", -0.254)]:
        [limit] = candidate.limits
        assert candidate.prediction.block == limit.prediction.block == block
        assert boundary - 1e-6 < float(candidate.natural["A"]) < boundary
        assert candidate.prediction.support.status == limit.prediction.support.status == "untested"
        assert limit.bounds[1] < limit.upper
        assert limit.verdict == "pass"
        assert rounded(candidate).limit.verdict == "fail"


@pytest.mark.reference
def test_one_passing_block_does_not_cover_the_other(blocked_fit):
    unconstrained, _ = blocked_fit(upper=2.9, constrain=False)
    early, late = unconstrained.candidates
    assert early.limits[0].prediction.estimate == pytest.approx(2.65)
    assert late.limits[0].prediction.estimate == pytest.approx(3.15)
    assert (early.limits[0].verdict, late.limits[0].verdict) == ("pass", "fail")

    constrained, _ = blocked_fit(upper=1.25)
    [candidate] = constrained.candidates
    assert candidate.prediction.block == "early"
    assert candidate.limits[0].verdict == "pass"
    assert constrained.candidate_refusal.blocks == ["late"]
    assert constrained.candidate_refusal.reason == "no_feasible_setting"


@pytest.mark.reference
def test_unlabeled_block_is_excluded_even_when_the_named_search_fails(blocked_fit):
    fit, _ = blocked_fit(first=None)
    [candidate] = fit.candidates
    assert candidate.prediction.block == "late"
    assert fit.candidate_refusal.reason == "execution_block_required"
    assert not fit.candidate_refusal.blocks

    failed, _ = blocked_fit(first=None, upper=1.25)
    assert not failed.candidates
    assert failed.candidate_refusal.reason == "execution_block_required"
    assert failed.candidate_refusal.blocks == ["late"]
    assert failed.candidate_refusal.response_labels == ["Acetate"]


def test_empty_block_refuses_the_entire_limited_fit(blocked_fit):
    unconstrained, _ = blocked_fit(missing="late", constrain=False)
    early, late = unconstrained.candidates
    for candidate in (early, late):
        [limit] = candidate.limits
        assert (limit.verdict, limit.reason) == ("unknown", "empty_cell")
        assert limit.prediction is limit.bounds is None
    constrained, _ = blocked_fit(missing="late")
    assert not constrained.candidates
    assert constrained.candidate_refusal.reason == "limited_response_not_fitted"


def _coding_author():
    return PersonOrigin(
        kind="person",
        actor="Scientist",
        principal_id=uuid4(),
        time=datetime(2026, 1, 1, tzinfo=UTC),
        level="experiment",
        analysis_plan_revision=2,
    )


@pytest.mark.reference
def test_a_serialized_setting_passes_its_limit_on_replay(prepared_studies):
    levels = (
        "10000000000000000000.000000000000000001",
        "10000000000000000000.000000000000000002",
        "10000000000000000000.000000000000000003",
    )
    values = (-1.0, 0.0, -1.0)
    lower = -2.0
    factor = ActiveFactor(uuid4(), "X", 1, "numeric")
    primary = prepared_studies.response("A").model_copy(
        update={"objective": ResponseObjective.MAXIMIZE}
    )
    other = prepared_studies.response("B").model_copy(
        update={"objective": ResponseObjective.DESCRIPTIVE}
    )
    runs = [
        prepared_studies.run(
            {primary.id: value, other.id: x - 1 + (-0.05 if copy == 1 else 0.05)},
            {factor.id: levels[x]},
            design_role="factorial",
            id=UUID(int=2 * x + copy),
        )
        for x, value in enumerate(values)
        for copy in (1, 2)
    ]
    study = prepared_studies.study([primary, other], runs)
    limit = AnalysisPlanResponseLimit(response_id=other.id, lower=lower)
    read, predictors, _ = study_effects(
        study,
        [factor],
        prepared_studies.raw(study),
        replace(
            EFFECTS_PLAN,
            revision=2,
            factor_codings={factor.id: ("number", _coding_author())},
            model="full_quadratic",
            constrain_candidates=True,
            response_limits={other.id: limit},
        ),
    )
    fit = read.responses[0].fit
    assert isinstance(fit, EffectsFit)
    [candidate] = json.loads(fit.model_dump_json())["candidates"]
    assert candidate["limits"][0]["verdict"] == "pass"
    setting = candidate["natural"]
    named = named_prediction(
        read.responses[1],
        predictors[other.id],
        limit,
        read.factor_ids,
        [f"{factor.id}:{setting['X']}"],
        None,
    )
    assert named.limit is not None and named.limit.verdict == "pass"
    request = EquipmentSettingRequest.model_validate_json(
        json.dumps(
            {
                "response_id": str(primary.id),
                "inputs_digest": read.equipment[primary.id].inputs_digest,
                "setting": {str(factor.id): {"value": setting["X"], "half_width": "0"}},
            }
        )
    )
    point = request.setting[factor.id]
    check = check_equipment_setting(
        predictors[primary.id],
        [ResponseConstraint(predictors[other.id], limit)],
        {"X": point.value},
        half_widths={"X": point.half_width},
    )
    assert check["center"]["status"] == check["tolerance"]["status"] == "pass"


@pytest.mark.reference
def test_a_shared_rounded_code_does_not_extend_the_limit_fit(prepared_studies):
    factor = ActiveFactor(uuid4(), "X", 1, "numeric")
    primary = prepared_studies.response("A").model_copy(
        update={"objective": ResponseObjective.MAXIMIZE}
    )
    other = prepared_studies.response("B").model_copy(
        update={"objective": ResponseObjective.DESCRIPTIVE}
    )
    rows = [
        ("-1", -1.0, 1.0),
        ("0", 0.0, 1.0),
        ("0.999999999999999999", None, 1.0),
        ("1", 1.0, None),
    ]
    study = prepared_studies.study(
        [primary, other],
        [
            prepared_studies.run(
                {primary.id: x, other.id: y}, {factor.id: level}, design_role="factorial"
            )
            for level, x, y in rows * 2
        ],
    )
    limits = {other.id: AnalysisPlanResponseLimit(response_id=other.id, upper=2)}
    read, _, _ = study_effects(
        study,
        [factor],
        prepared_studies.raw(study),
        replace(
            EFFECTS_PLAN,
            revision=2,
            factor_codings={factor.id: ("number", _coding_author())},
            model="full_quadratic",
            response_limits=limits,
        ),
    )
    fit = read.responses[0].fit
    assert isinstance(fit, EffectsFit)
    [candidate] = fit.candidates
    assert candidate.natural == {"X": Decimal("1")}
    [limit] = candidate.limits
    assert limit.prediction is not None
    assert limit.prediction.support.status == "outside_range"
    assert limit.verdict == "unknown"


def test_block_limit_without_support_is_unknown_even_inside_the_limit(blocked_fit):
    fit, _ = blocked_fit(missing="high", upper=4, constrain=False)
    early, late = fit.candidates
    for candidate in (early, late):
        [limit] = candidate.limits
        assert limit.prediction.support.status == "outside_range"
        assert limit.bounds[1] < 4
        assert limit.verdict == "unknown"


@pytest.mark.parametrize(
    ("estimate", "noise", "bounds", "verdict"),
    [
        (1.6, 0.29657566169427, (1.1, 2.1), "unknown"),
        (1.6, 0.17794539701656, (1.3, 1.9), "pass"),
        (2.2, 0.08897269850828, (2.05, 2.35), "fail"),
    ],
)
def test_acetate_limit_uses_its_own_fit_at_the_candidate(
    read_box, estimate, noise, bounds, verdict
):
    optimized, acetate = read_box([estimate] * 13 + [estimate + noise, estimate - noise])

    [candidate] = optimized["fit"]["candidates"]
    [limit] = candidate["limits"]
    assert limit["prediction"]["estimate"] == pytest.approx(estimate)
    assert limit["verdict"] == verdict
    assert limit["bounds"] == limit["prediction"]["one_sided"]
    assert limit["bounds"] == pytest.approx(bounds, abs=1e-6)
    assert not acetate["fit"].get("candidates")


def test_limited_responses_do_not_constrain_the_search(read_box):
    rows = _fixture("F")["inputs"]["units"]
    optimized, acetate = read_box([None if row["levels"][0] == "3.25" else 1.6 for row in rows])

    [candidate] = optimized["fit"]["candidates"]
    assert candidate["coded"]["A"] == pytest.approx(0.887968, abs=1e-6)
    [limit] = candidate["limits"]
    assert acetate["fit"]["supported_region"]["tested_ranges"]["A"] == [-1, 0]
    support = limit["prediction"]["support"]
    assert support["status"] == "outside_range" and support["factors"] == ["A"]
    assert limit["verdict"] == "unknown"


def test_constrained_search_stays_inside_the_other_responses_smaller_box(read_box):
    rows = _fixture("F")["inputs"]["units"]
    values = [
        None
        if row["levels"][0] == "3.25"
        else 1.6 + (0.0 if i < 12 else (-0.01, 0.0, 0.01)[i - 12])
        for i, row in enumerate(rows)
    ]
    optimized, _ = read_box(values, constrain=True)

    [candidate] = optimized["fit"]["candidates"]
    [limit] = candidate["limits"]
    assert candidate["coded"]["A"] == pytest.approx(0, abs=1e-6)
    assert candidate["on_box_face"]
    assert limit["prediction"]["support"]["status"] in ("tested", "untested")
    assert limit["verdict"] == "pass"


@pytest.mark.reference
def test_missing_acetate_value_moves_the_candidate_to_the_acetate_leverage_boundary(read_box):
    rows = _fixture("F")["inputs"]["units"]
    values = [
        None
        if row["levels"] == ["3.25", "0.35", "6.15"]
        else 1.6 + (0.0 if i < 12 else (-0.01, 0.0, 0.01)[i - 12])
        for i, row in enumerate(rows)
    ]
    optimized, _ = read_box(values, constrain=True)

    [candidate] = optimized["fit"]["candidates"]
    [limit] = candidate["limits"]
    assert candidate["prediction"]["estimate"] == pytest.approx(6.42569, abs=1e-5)
    assert candidate["prediction"]["support"]["leverage"] < 0.5
    assert candidate["on_leverage_boundary"]
    assert limit["prediction"]["support"]["leverage"] == pytest.approx(1)
    assert limit["prediction"]["support"]["status"] == "untested"


def test_descriptive_quadratic_has_no_candidate(read_box):
    responses = read_box([1.6] * 15, objective=ResponseObjective.DESCRIPTIVE)

    assert [response["fit"]["model"] for response in responses] == ["full_quadratic"] * 2
    assert all(not response["fit"].get("candidates") for response in responses)


def test_exploratory_response_limit_has_an_unknown_verdict(read_box, lenth_example_iv, monkeypatch):
    units, factors = lenth_example_iv
    screening = fit_study_effects(
        units, factors, Scale.RAW, test_level=0.05, power=0.8, model="two_factor_interactions"
    )
    assert isinstance(screening, EffectsScreeningFit)
    fit_response = study_effects_read.fit_effects_design

    def fit(design, values, *args, **kwargs):
        if all(row == [0.25] for row in values):
            return screening
        return fit_response(design, values, *args, **kwargs)

    monkeypatch.setattr(study_effects_read, "fit_effects_design", fit)
    optimized, acetate = read_box([0.25] * 15)

    assert acetate["fit"]["kind"] == "exploratory"
    [candidate] = optimized["fit"]["candidates"]
    [limit] = candidate["limits"]
    assert (limit["verdict"], limit["reason"]) == ("unknown", "exploratory_screening")
    assert limit["prediction"] is None
    assert limit["bounds"] is None


def _quadratic_limit(prepared_studies, offset, upper):
    factor = ActiveFactor(uuid4(), "Dose", 1, "numeric")
    response = prepared_studies.response()
    limit = AnalysisPlanResponseLimit(response_id=response.id, upper=float(offset + upper))
    plan = replace(
        EFFECTS_PLAN,
        revision=2,
        factor_codings={factor.id: ("number", _coding_author())},
        model="full_quadratic",
        response_limits={response.id: limit},
        constrain_candidates=True,
    )
    runs = [
        prepared_studies.run(
            {response.id: float(offset + 5 - x * x + error)},
            {factor.id: str(x)},
            id=UUID(int=i),
            block_label=None,
            design_role="factorial" if x else "center_point",
        )
        for i, (x, error) in enumerate(product((-1, 0, 1), (-1, 1)), 1)
    ]
    study = prepared_studies.study([response], runs)
    read, predictors, _ = study_effects(study, [factor], prepared_studies.raw(study), plan)
    fit = read.responses[0].fit
    assert isinstance(fit, EffectsFit)
    return fit, predictors[response.id], limit


@pytest.mark.reference
@pytest.mark.parametrize("offset", [0, 2**39, 2**40])
@pytest.mark.parametrize("upper, passes", [(6, False), (12, True)])
def test_quadratic_limit_and_responses_move_together(prepared_studies, offset, upper, passes):
    fit, predictor, limit = _quadratic_limit(prepared_studies, offset, upper)
    assert fit.residual_sum_of_squares == pytest.approx(6)
    assert fit.residual_sd == pytest.approx(1.4142135623730951)
    predictions = [predictor.predict({"Dose": i / 4}) for i in range(-4, 5)]
    assert [
        limit_verdict(prediction, upper=limit.upper)["verdict"] for prediction in predictions
    ] == ["pass" if passes else "unknown"] * 9
    assert bool(fit.candidates) is passes
    if passes:
        assert fit.candidates[0].coded["Dose"] == pytest.approx(0, abs=1e-12)
    else:
        assert fit.candidate_refusal is not None
        assert fit.candidate_refusal.reason == "no_feasible_setting"


@pytest.mark.reference
@pytest.mark.parametrize(
    ("offset", "upper", "setting", "estimate"),
    [
        (0, 8.5, -0.5835231714, 4.6595007085),
        (2**40, 8.5, -0.5838342436, 4.6591796875),
        (0, 8.0761, -0.9906870917, 4.0185390863),
    ],
)
def test_constrained_search_finds_the_negative_optimum_on_an_interior_tie(
    prepared_studies, offset, upper, setting, estimate
):
    """Match R predict.lm(interval = "prediction", level = 0.9) on 5 - x^2 +- 1.

    One-sided 95% upper bounds are 8.076145 at +-1 and 9.076145 at 0; upper limit 8.5 ties
    at +-0.58352317 (tie rule picks negative), shifting to -0.58383424 at offset 2^40, and
    upper limit 8.0761 passes near -0.99068709.
    """
    fit, _, _ = _quadratic_limit(prepared_studies, offset, upper)
    [candidate] = fit.candidates
    [limit] = candidate.limits
    assert candidate.coded["Dose"] == pytest.approx(setting, abs=1e-6)
    assert candidate.prediction.estimate - offset == pytest.approx(estimate, abs=1e-6)
    assert candidate.prediction.support.status == "untested"
    assert limit.verdict == "pass"
    assert limit.bounds[1] < offset + upper


@pytest.fixture
def distant_optimum(prepared_studies):
    """Minimize (X − 500)² with a log limit fitted only at X = 0, 1 and 1000."""
    factor = ActiveFactor(uuid4(), "X", 1, "numeric")
    primary = prepared_studies.response("Primary").model_copy(
        update={"objective": ResponseObjective.MINIMIZE}
    )
    other = prepared_studies.response("Limited").model_copy(
        update={"objective": ResponseObjective.DESCRIPTIVE}
    )

    def load(second_zero, one):
        limited = [1.0, second_zero, one, None, None, 1.0]
        study = prepared_studies.study(
            [primary, other],
            [
                prepared_studies.run(
                    {primary.id: float((x - 500) ** 2), other.id: value},
                    {factor.id: str(x)},
                    block_label=None,
                )
                for x, value in zip((0, 0, 1, 400, 400, 1000), limited, strict=True)
            ],
        )
        limit = AnalysisPlanResponseLimit(response_id=other.id, upper=2)
        return EffectsInputs(
            study=study,
            factors=(factor,),
            scales=prepared_studies.raw(study) | {other.id: prepared_studies.scale(Scale.LOG)},
            plan=replace(
                EFFECTS_PLAN,
                revision=2,
                factor_codings={factor.id: ("number", _coding_author())},
                model="full_quadratic",
                response_limits={other.id: limit},
            ),
            planned_units=(),
            unexecuted_units=(),
            unit_symbols={},
            control_levels={},
            response_ids=(primary.id,),
        )

    return load


# Without residual variance the mean overflows in decimal arithmetic. With it, either the mean
# or only the upper prediction bound overflows in binary64.
OVERFLOWING = pytest.mark.parametrize(
    ("second_zero", "one"), [(1.0, 18.0), (1.0001, 18.0), (1.001, 17.0)]
)


@pytest.mark.reference
@OVERFLOWING
@pytest.mark.parametrize("purpose", ["display", "prediction"])
def test_an_overflowing_limit_keeps_the_candidate_and_safe_settings(
    distant_optimum, purpose, second_zero, one
):
    inputs = distant_optimum(second_zero, one)
    fitted = fit_effects(inputs, purpose=purpose)
    [response] = fitted.effects.responses
    assert isinstance(response.fit, EffectsFit)
    [candidate] = response.fit.candidates
    assert float(candidate.natural["X"]) == pytest.approx(500)
    assert candidate.prediction.estimate == pytest.approx(0, abs=1e-6)
    assert candidate.prediction.support.status == "untested"

    [limit] = candidate.limits
    assert (limit.verdict, limit.reason) == ("unknown", "prediction_out_of_bounds")
    assert limit.prediction is limit.bounds is None
    predictor = fitted.predictors[limit.response_id]
    evaluated = predictor.evaluate(candidate.coded)
    assert evaluated.support["status"] == "hidden_extrapolation"
    # Lagrange weights at 500 for X = 1 and for the mean of the two logs at X = 0.
    assert evaluated.estimate == pytest.approx(
        250_000 / 999 * math.log(one) - 249.5 * math.log(second_zero) / 2
    )

    [factor] = inputs.factors

    def predict(identity, x):
        return named_prediction(
            response.model_copy(update={"response_id": identity}),
            fitted.predictors[identity],
            inputs.plan.response_limits.get(identity),
            fitted.effects.factor_ids,
            [f"{factor.id}:{x}"],
            None,
        )

    assert predict(response.response_id, 0).prediction.estimate == pytest.approx(250_000)
    safe = predict(limit.response_id, 0)
    assert safe.prediction.estimate == pytest.approx(math.sqrt(second_zero))
    assert safe.limit.verdict == ("unknown" if second_zero == 1.0 else "pass")
    with pytest.raises(Refusal) as refused:
        predict(limit.response_id, 500)
    assert isinstance(refused.value.detail, dict)
    assert refused.value.detail["code"] == limit.reason


@OVERFLOWING
def test_an_effects_artifact_renders_with_an_overflowing_limit(distant_optimum, second_zero, one):
    inputs = distant_optimum(second_zero, one)
    [identity] = inputs.response_ids
    spec = EffectsSpec(
        kind="effects:v1",
        title="Effects",
        experiment_id=inputs.study.experiment_id,
        response_id=identity,
    )
    selection = PreparedSelection(response_ids=[identity])
    payload, _, _, _ = render_effects_artifact(LoadedEffectsArtifact(spec, selection, inputs))
    [candidate] = json.loads(json.dumps(payload, allow_nan=False))["response"]["fit"]["candidates"]
    [limit] = candidate["limits"]
    assert limit["verdict"] == "unknown"
    assert limit["reason"] == "prediction_out_of_bounds"
    assert limit["prediction"] is limit["bounds"] is None


@pytest.mark.reference
def test_a_finite_hidden_extrapolation_keeps_its_prediction(distant_optimum):
    [response] = fit_effects(distant_optimum(1.0, 2.0)).effects.responses
    assert isinstance(response.fit, EffectsFit)
    [candidate] = response.fit.candidates
    [limit] = candidate.limits
    assert (limit.verdict, limit.reason) == ("unknown", None)
    assert limit.prediction is not None
    assert limit.prediction.support.status == "hidden_extrapolation"
    assert limit.prediction.estimate == pytest.approx(2 ** (250_000 / 999))
    assert limit.bounds == limit.prediction.one_sided
