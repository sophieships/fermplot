"""The Effects digest and a saved artifact's pins both name the results the read uses."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.effects_artifacts import EffectsSpec
from app.schemas.prepared_study import PreparedEvidence, PreparedRefresh, PreparedSelection
from app.schemas.retained_inputs import RetainedUnit, ScalarCensoringBounds
from app.services.artifact_effects import LoadedEffectsArtifact, render_effects_artifact
from app.services.artifact_preparation import input_vector_hash
from app.services.effects.fit import StudyUnit
from app.services.effects.retained.inputs import EffectsInputs, fit_effects
from app.services.effects.retained.prepared_design import ActiveFactor
from scripts.effects_reference.designs import box_behnken, fraction
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies

UNCOMPUTED = object()
UNITS = len(box_behnken())
PLOTS = [(a, b) for a in (-1, -1, 1, 1) for b in (-1, 1)]
SHOWN = (0.5, 0, 0)
MISSING_A_LEVEL = (0.5, 0)


@pytest.fixture
def design(prepared_studies):
    """Build a study from its settings and first response, with limits on a second response."""

    def cell(response_id, value):
        freshness = "uncomputed" if value is UNCOMPUTED else "current"
        [made] = prepared_studies.run({response_id: value}, freshness=freshness).cells
        return made

    def build(settings, observed, *, kind="numeric", strata=None, model="full_quadratic"):
        names = "ABCDE"[: len(settings[0])]
        factors = tuple(ActiveFactor(uuid4(), name, i, kind) for i, name in enumerate(names, 1))
        target = prepared_studies.response("Yield")
        limited = prepared_studies.response("Acetate").model_copy(
            update={"objective": ResponseObjective.DESCRIPTIVE, "is_primary": False, "position": 2}
        )

        def run(value, levels, **declarations):
            planned = {factor.id: str(v) for factor, v in zip(factors, levels, strict=False)}
            return prepared_studies.run({target.id: value}, planned, **declarations)

        centers = [kind == "numeric" and not any(levels) for levels in settings]
        plots = [{"whole_plot_label": str(i // 2)} if strata else {} for i in range(len(settings))]
        runs = [
            run(value, levels, design_role="center_point" if center else "factorial", **plot)
            for value, levels, center, plot in zip(observed, settings, centers, plots, strict=True)
        ]
        planned = tuple(
            StudyUnit(
                str(i), "1", dict(zip(names, map(str, levels), strict=True)), (), True, center
            )
            for i, (levels, center) in enumerate(zip(settings, centers, strict=True))
        )

        experiment = uuid4()

        def limits(values):
            return [cell(limited.id, value) for value in values]

        def validation(levels=SHOWN, **declarations):
            made = run(4.0, levels, design_role="validation", **declarations)
            return made.model_copy(update={"cells": [*made.cells, cell(limited.id, 1.0)]})

        def inputs(
            limit_cells,
            confirmations=(),
            *,
            lower=0,
            constrain=True,
            subset=False,
            objective=target.objective,
            archived=(),
        ):
            rows = [
                row.model_copy(
                    update={"cells": [*row.cells, limit_cell], "archived": i in archived}
                )
                for i, (row, limit_cell) in enumerate(zip(runs, limit_cells, strict=True))
            ]
            responses = [target.model_copy(update={"objective": objective}), limited]
            study = prepared_studies.study(
                responses,
                [*rows, *confirmations],
                experiment_id=experiment,
                selection=PreparedSelection(response_ids=[item.id for item in responses]),
            )
            limit = AnalysisPlanResponseLimit(response_id=limited.id, lower=lower, upper=2)
            return EffectsInputs(
                study=study,
                factors=factors,
                scales=prepared_studies.raw(study),
                plan=replace(
                    EFFECTS_PLAN,
                    model=model,
                    model_factor_ids=(factors[0].id,) if subset else (),
                    constrain_candidates=constrain,
                    response_limits={limited.id: limit},
                    factor_strata={
                        factor.id: stratum
                        for factor, stratum in zip(factors, strata or (), strict=False)
                    },
                ),
                planned_units=planned,
                unexecuted_units=(),
                unit_symbols={},
                control_levels={},
                response_ids=(target.id,),
            )

        def save(*args, **options):
            loaded_inputs = inputs(*args, **options)
            spec = EffectsSpec(
                kind="effects:v1",
                title="Yield effects",
                experiment_id=loaded_inputs.study.experiment_id,
                response_id=target.id,
            )
            loaded = LoadedEffectsArtifact(
                spec, PreparedSelection(response_ids=[target.id]), loaded_inputs
            )
            payload, edges, manifest, extra = render_effects_artifact(loaded)
            selection = manifest["selection"]
            pins = {(item.response_id, item.run_id) for item in extra["cells"]}
            pinned = {UUID(key) for key in selection["selection"]["response_ids"]}
            active = {row.id for i, row in enumerate(runs) if i not in options.get("archived", ())}
            assert {pin for pin in pins if pin[1] in {row.id for row in runs}} == {
                (response, run_id) for response in pinned for run_id in active
            }
            return SimpleNamespace(
                response=payload["response"],
                fit=payload["response"]["fit"],
                digest=payload["inputs_digest"],
                equipment=extra["effects"].equipment,
                limits_pinned=limited.id in pinned,
                pins=pins,
                archived=selection["archived_run_ids"],
                input_hash=input_vector_hash(tuple(edges), selection),
                uncomputed=[
                    key for group in selection["uncomputed_cells"] for key in group["run_ids"]
                ],
            )

        return SimpleNamespace(
            runs=[row.id for row in runs],
            target=target.id,
            limited=limited.id,
            limits=limits,
            validation=validation,
            inputs=inputs,
            save=save,
        )

    return SimpleNamespace(build=build, cell=cell)


@pytest.fixture
def surface(design):
    return design.build(
        box_behnken(),
        [float(8 - (a - 0.65) ** 2 - b**2 - c**2) for a, b, c in box_behnken()],
    )


@pytest.fixture
def replaced(design):
    """Give a run a new result for one response, changing nothing else."""

    def replace_result(run, response_id, value=4.0, **changes):
        made = design.cell(response_id, value).model_copy(update=changes)
        cells = [made if cell.response_id == response_id else cell for cell in run.cells]
        return run.model_copy(update={"cells": cells})

    return replace_result


NOISY_ONE = [1.0] * 12 + [0.95, 1.0, 1.05]
NOISY_THREE = [3.0] * 12 + [2.95, 3.0, 3.05]


@pytest.mark.parametrize(
    ("values", "options", "reason"),
    [
        (NOISY_THREE, {}, "no_feasible_setting"),
        ([1.0, 9.0] * 7 + [1.0], {}, "prediction_interval_too_wide"),
        ([UNCOMPUTED] + NOISY_ONE[1:], {}, "limited_response_not_fitted"),
        ([None] * 8 + NOISY_ONE[8:], {}, "limited_response_not_fitted"),
        (NOISY_THREE, {"constrain": False}, None),
    ],
    ids=["infeasible", "too-wide", "outstanding", "refused-fit", "unconstrained"],
)
def test_a_search_uses_the_limited_results_that_can_change_it(surface, values, options, reason):
    saved = surface.save(surface.limits(values), **options)
    assert saved.fit.get("candidate_refusal", {}).get("reason") == reason
    assert bool(saved.fit.get("candidates")) is (reason is None)
    assert saved.limits_pinned
    assert len(saved.uncomputed) == values.count(UNCOMPUTED)

    changed = surface.save(surface.limits(NOISY_ONE), **options)
    [candidate] = changed.fit["candidates"]
    assert candidate["limits"][0]["verdict"] == "pass"
    assert changed.limits_pinned
    assert changed.digest != saved.digest


@pytest.mark.parametrize(
    "options",
    [{"subset": True}, {"objective": ResponseObjective.DESCRIPTIVE}],
    ids=["exploratory-model", "no-objective"],
)
def test_a_fit_without_a_search_leaves_out_the_limited_results(surface, options):
    saved = surface.save(surface.limits([3.0] * UNITS), **options)
    changed = surface.save(surface.limits([1.0] * UNITS), **options)
    assert not saved.fit.get("candidates")
    assert not saved.limits_pinned
    assert changed.digest == saved.digest


def test_a_categorical_quadratic_leaves_out_the_limited_results(design):
    categories = design.build(
        [("a",), ("a",), ("b",), ("b",)], [1.0, 2.0, 4.0, 5.0], kind="categorical"
    )
    saved = categories.save(categories.limits([3.0, 3.5, 3.0, 3.5]))
    changed = categories.save(categories.limits([1.0, 1.5, 1.0, 1.5]))
    assert saved.fit["model"] == "full_quadratic"
    assert not saved.fit.get("candidates") and not saved.fit.get("candidate_refusal")
    assert not saved.limits_pinned
    assert changed.fit == saved.fit
    assert changed.digest == saved.digest


def test_archiving_the_run_without_a_limited_result_changes_the_saved_refusal(design):
    quadratic = design.build(
        [(level,) for level in (-1, -1, 0, 0, 1, 1)], [12.0, 14.0, 14.0, 16.0, 12.0, 14.0]
    )
    limits = quadratic.limits([0.95, 1.05, 0.95, 1.05, 1.0, UNCOMPUTED])
    saved = quadratic.save(limits)
    assert saved.fit["candidate_refusal"]["reason"] == "limited_response_not_fitted"
    assert saved.archived == []

    changed = quadratic.save(limits, archived=(5,))
    [candidate] = changed.fit["candidates"]
    assert candidate["limits"][0]["verdict"] == "pass"
    assert changed.archived == [str(quadratic.runs[5])]
    assert changed.digest != saved.digest


def test_studies_with_different_archived_runs_never_share_saved_evidence(surface):
    limits = surface.limits([1.0] * UNITS)
    first, second = (surface.validation(sample_role="blank") for _ in range(2))

    def save(archived):
        return surface.save(
            limits,
            [run.model_copy(update={"archived": run is archived}) for run in (first, second)],
        )

    one, other = save(first), save(second)
    assert one.response == other.response
    assert one.input_hash != other.input_hash


def test_the_job_state_of_a_missing_limited_result_is_not_an_input(surface):
    cells = surface.limits([UNCOMPUTED] + [1.0] * (UNITS - 1))

    def read(status):
        refresh = PreparedRefresh(dependency_digest="0" * 64, status=status, job_id=None)
        return surface.save([cells[0].model_copy(update={"refresh": refresh}), *cells[1:]])

    needed, cancelled = read("needed"), read("cancelled")
    assert cancelled.fit["candidate_refusal"]["reason"] == "limited_response_not_fitted"
    assert (cancelled.digest, cancelled.pins) == (needed.digest, needed.pins)


CENSORED = PreparedEvidence.model_construct(
    output_unit=None,
    resolver_exclusions={"result_censored": 1},
    censoring_bounds=ScalarCensoringBounds(
        left_count=0, largest_left_limit=None, right_count=1, smallest_right_limit=12.0
    ),
)


@pytest.mark.parametrize(
    ("value", "changes", "shown"),
    [
        (4.0, {}, 4.0),
        (4.0, {"freshness": "stale"}, None),
        (4.0, {"evidence": CENSORED}, None),
        (None, {}, None),
        (UNCOMPUTED, {}, None),
    ],
    ids=["current", "stale", "censored", "no-value", "uncomputed"],
)
def test_a_compared_run_contributes_only_the_saved_responses_result(
    surface, replaced, value, changes, shown
):
    limits = surface.limits([1.0] * UNITS)
    run = replaced(surface.validation(), surface.target, value, **changes)
    saved = surface.save(limits, [run])
    [group] = saved.fit["confirmations"]
    assert [(item["run_id"], item["value"]) for item in group["runs"]] == [(str(run.id), shown)]
    assert saved.limits_pinned
    assert {pin for pin in saved.pins if pin[1] == run.id} == {(surface.target, run.id)}
    assert saved.uncomputed == ([str(run.id)] if value is UNCOMPUTED else [])

    recalculated = surface.save(limits, [replaced(run, surface.target)])
    assert recalculated.digest != saved.digest
    assert recalculated.pins == saved.pins

    other = surface.save(limits, [replaced(run, surface.limited, 9.0)])
    assert other.fit == saved.fit
    assert (other.digest, other.pins) == (saved.digest, saved.pins)

    # An equipment check predicts from the fits and reports no comparison.
    assert saved.equipment[surface.target] == recalculated.equipment[surface.target]


def test_a_run_missing_a_planned_level_contributes_its_declaration_only(surface, replaced):
    limits = surface.limits([1.0] * UNITS)
    group = {"replicate_kind": "grouped", "replicate_group": "P"}
    shown = surface.validation(**group)
    incomplete = surface.validation(MISSING_A_LEVEL, **group)

    saved = surface.save(limits, [shown, incomplete])
    [comparison] = saved.fit["confirmations"]
    assert [item["run_id"] for item in comparison["runs"]] == [str(shown.id)]
    assert comparison["reason"] == "replicate_group_inconsistent"
    assert incomplete.id not in {run for _, run in saved.pins}

    for value in (9.0, None, UNCOMPUTED):
        changed = surface.save(limits, [shown, replaced(incomplete, surface.target, value)])
        assert changed.fit == saved.fit
        assert (changed.digest, changed.pins) == (saved.digest, saved.pins)

    alone = incomplete.unit.model_copy(update={"replicate_group": "Q"})
    separated = surface.save(limits, [shown, incomplete.model_copy(update={"unit": alone})])
    [comparison] = separated.fit["confirmations"]
    assert comparison.get("reason") is None
    assert separated.digest != saved.digest


@pytest.mark.parametrize(
    ("settings", "observed", "options", "outcome"),
    [
        (PLOTS, [4.0] + [None] * 7, {"model": "main_effects"}, ("refused", None, False)),
        (
            [*map(tuple, fraction(4, (0, 1, 2, 3)))],
            [float(i % 7) for i in range(16)],
            {"model": "two_factor_interactions"},
            ("fitted", "exploratory", False),
        ),
        (
            PLOTS,
            [1.0, 2.5, 1.5, 3.0, 4.0, 6.5, 5.0, 6.0],
            {"model": "main_effects", "strata": ("whole_plot", "sub_plot")},
            ("fitted", None, True),
        ),
    ],
    ids=["refused", "screening", "split-plot"],
)
def test_an_outcome_without_comparisons_leaves_out_confirmation_results(
    design, replaced, settings, observed, options, outcome
):
    built = design.build(settings, observed, **options)
    limits = built.limits([1.0] * len(settings))
    plot = {"whole_plot_label": "new"} if "strata" in options else {}
    run = built.validation(settings[0], **plot)
    saved = built.save(limits, [run])
    fit = saved.fit or {}
    assert (saved.response["outcome"], fit.get("kind"), "whole_plot_error" in fit) == outcome
    assert not fit.get("confirmations")
    assert run.id not in {key for _, key in saved.pins}
    assert built.save(limits, [replaced(run, built.target, 9.0)]).digest == saved.digest


GRAMS = PreparedEvidence.model_construct(
    output_unit=RetainedUnit(
        id=uuid4(),
        symbol="g/L",
        base_unit_id=None,
        factor_numerator=None,
        factor_denominator=None,
        offset_numerator=None,
        offset_denominator=None,
    ),
    resolver_exclusions={},
    censoring_bounds=None,
)


@pytest.mark.parametrize("levels", [SHOWN, MISSING_A_LEVEL], ids=["compared", "incomplete"])
def test_a_displayed_unit_comes_from_a_fitted_result(surface, replaced, levels):
    limits = surface.limits([UNCOMPUTED] * UNITS)
    run = replaced(surface.validation(levels), surface.limited, UNCOMPUTED)
    saved = surface.save(limits, [run], constrain=False)
    [limit] = saved.fit["candidates"][0]["limits"]
    assert (limit["unit"], limit["reason"]) == (None, "responses_not_current")

    result = replaced(run, surface.limited, 1.0, evidence=GRAMS)
    excluded = surface.save(limits, [result], constrain=False)
    assert excluded.response == saved.response
    assert (excluded.digest, excluded.pins) == (saved.digest, saved.pins)

    published = surface.limits([1.0])[0].model_copy(update={"evidence": GRAMS})
    fitted = surface.save([published, *limits[1:]], [run], constrain=False)
    [limit] = fitted.fit["candidates"][0]["limits"]
    assert (limit["unit"], limit["reason"]) == ("g/L", "responses_not_current")
    assert fitted.pins == saved.pins
    assert fitted.digest != saved.digest


def test_every_read_of_a_response_gives_the_same_digest(surface, replaced):
    limits = surface.limits([1.0] * UNITS)
    run = surface.validation()

    def digests(confirmation, response_ids, purpose="display"):
        inputs = replace(surface.inputs(limits, [confirmation]), response_ids=response_ids)
        effects = fit_effects(inputs, purpose=purpose).effects
        return {item.response_id: item.inputs_digest for item in effects.responses}

    whole = digests(run, None)
    for identity in (surface.target, surface.limited):
        for purpose in ("display", "prediction"):
            assert digests(run, (identity,), purpose) == {identity: whole[identity]}

    changed = digests(replaced(run, surface.limited, 1.5), None)
    assert changed[surface.limited] != whole[surface.limited]
    assert changed[surface.target] == whole[surface.target]
