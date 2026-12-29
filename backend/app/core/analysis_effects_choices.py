"""Analysis choices for study design and Effects."""

from collections.abc import Mapping
from typing import Literal

from app.core.analysis_choice_types import ChoiceEffect, ChoiceEntry, ChoiceLevel

EffectsChoiceKey = Literal[
    "analysis_scale",
    "cohort_exclusion",
    "effects_comparison_family",
    "effects_equivalence_interval",
    "effects_equivalence_target",
    "effects_factor_coding",
    "effects_lack_of_fit",
    "effects_lenth_screening",
    "effects_limit_verdict",
    "effects_model_terms",
    "effects_outlier_test",
    "effects_optimum_search",
    "effects_prediction_interval",
    "effects_response_limits",
    "effects_reference_level",
    "effects_replicate_mean",
    "effects_run_eligibility",
    "effects_supported_region",
    "effects_test_level_and_power",
    "effects_unresolved_is_not_no_difference",
    "run_design",
]

_EFFECTS_MODEL_TEST = (
    "tests/test_study_effects.py"
    "::test_balanced_blocked_factorial_matches_the_textbook_two_way_analysis"
)
_RESPONSE_DEFAULTS_TEST = (
    "tests/test_response_definition_refusals.py"
    "::test_new_responses_default_to_descriptive_raw_and_non_primary"
)
_FIXED: frozenset[ChoiceLevel] = frozenset()
_ORGANIZATION: frozenset[ChoiceLevel] = frozenset({"organisation"})
_EXPERIMENT: frozenset[ChoiceLevel] = frozenset({"experiment"})
_RESPONSE: frozenset[ChoiceLevel] = frozenset({"response"})
_EFFECTS: frozenset[ChoiceEffect] = frozenset({"effects_read"})
_AUTHORING = "ResponseBatch.responses[ResponseUpsert]"

EFFECTS_CHOICES: Mapping[EffectsChoiceKey, ChoiceEntry] = {
    "analysis_scale": ChoiceEntry.default(
        "Effects analysis scale",
        _RESPONSE,
        _EFFECTS,
        "raw_analysis_scale",
        1,
        "Effects uses the raw scale unless you choose a log scale.",
        _RESPONSE_DEFAULTS_TEST,
        schema_paths=(f"{_AUTHORING}.analysis_scale",),
    ),
    "effects_comparison_family": ChoiceEntry.default(
        "Effects comparison family",
        _FIXED,
        _EFFECTS,
        "effects_adjustment_by_factor",
        2,
        "Two-level factors and block contrasts use pointwise intervals."
        " For factors with more than two levels, Effects uses Dunnett for comparisons with a"
        " declared control."
        " When maximizing or minimizing, Effects adds a Tukey–Kramer best-against-runner-up"
        " comparison if neither the best nor the runner-up is the control."
        " When both comparisons are present, the control comparison leads if the analysis plan's"
        " primary question is difference from control. Otherwise, the best-against-runner-up"
        " comparison leads."
        " Without a control or response limits, maximizing or minimizing uses Hsu's comparisons"
        " with the best (MCB). Without a control and with response limits, maximizing or minimizing"
        " uses Tukey–Kramer for all pairs over every level, computed before limits apply."
        " Limits remove only failing levels from the ranking. Levels with an unknown limit"
        " verdict remain eligible and are marked unknown."
        " All other cases use Tukey–Kramer for all pairs."
        " When an error stratum has no measurable residual variation, point estimates are"
        " retained while hypothesis tests and intervals for that stratum are withheld.",
        "tests/test_study_effects_comparisons.py::test_adjusted_intervals_match_independent_unequal_group_references",
        facts=("control_levels",),
        schema_paths=(
            "EffectsFit.comparison_family",
            "EffectsFit.effects.adjustment",
            "EffectsFit.ranking_limits.verdicts",
        ),
    ),
    "effects_equivalence_interval": ChoiceEntry.default(
        "Effects equivalence interval",
        _FIXED,
        _EFFECTS,
        "tost_interval",
        3,
        "Use a 1 − 2α interval at the pinned test level for two one-sided tests."
        " Both reported endpoints must lie strictly inside the margins. Round ratios"
        " after exponentiation. Equivalence is withheld when the error stratum has no"
        " measurable residual variation.",
        "tests/test_study_effects_reference.py::test_equivalence_matches_the_reference",
        schema_paths=("EffectsFit.equivalence.result.interval_level",),
    ),
    "effects_equivalence_target": ChoiceEntry(
        "declaration",
        "Effects equivalence target and margin",
        _RESPONSE,
        _EFFECTS,
        schema_paths=tuple(
            f"AnalysisPlanV1.equivalence_targets.{field}"
            for field in (
                "response_id",
                "factor_id",
                "level",
                "reference_level",
                "low",
                "high",
                "ratio_low",
                "ratio_high",
            )
        ),
    ),
    "effects_response_limits": ChoiceEntry(
        "declaration",
        "Effects response limits",
        _RESPONSE,
        _EFFECTS,
        schema_paths=(
            "AnalysisPlanV1.response_limits.lower",
            "AnalysisPlanV1.response_limits.upper",
        ),
    ),
    "effects_prediction_interval": ChoiceEntry.default(
        "Prediction interval",
        _FIXED,
        _EFFECTS,
        "effects_execution_block_prediction",
        1,
        "Use Student's t prediction bounds for the selected fitted block"
        " (Montgomery, Peck, and Vining, chapter 3).",
        "tests/test_study_effects_predictions.py::test_predictions_match_reference_probes",
        schema_paths=(
            "EffectsCandidatePrediction.estimate",
            "EffectsCandidatePrediction.prediction",
            "EffectsCandidatePrediction.one_sided",
            "EffectsConfirmationPrediction.estimate",
            "EffectsConfirmationPrediction.interval",
        ),
    ),
    "effects_supported_region": ChoiceEntry.default(
        "Supported region",
        _FIXED,
        _EFFECTS,
        "effects_fitted_region",
        1,
        "Use only the response's fitted units for tested ranges, categorical combinations,"
        " and maximum leverage (Montgomery, Peck, and Vining, chapter 3).",
        "tests/test_study_effects_predictions.py::test_support_names_the_factors_in_a_missing_categorical_combination",
        schema_paths=(
            "EffectsSupportedRegion.tested_ranges",
            "EffectsSupportedRegion.max_leverage",
            "EffectsPredictionSupport.status",
        ),
    ),
    "effects_optimum_search": ChoiceEntry.default(
        "Optimum search",
        _FIXED,
        _EFFECTS,
        "effects_supported_optimum",
        2,
        "Search each fitted block's supported response surface from several starting points"
        " (Myers, Montgomery, and Anderson-Cook, chapter 6) using SciPy SLSQP (Kraft, 1988)."
        " An analysis plan can require passing its response limits during the search.",
        "tests/test_study_effects_optimum.py::test_box_behnken_optimum_lies_on_the_leverage_boundary",
        schema_paths=("EffectsCandidate.coded", "AnalysisPlanV1.constrain_candidates"),
    ),
    "effects_limit_verdict": ChoiceEntry.default(
        "Limit verdict",
        _FIXED,
        _EFFECTS,
        "effects_one_new_run_limit",
        2,
        "Judge each limit with the one-sided bound or a range with the two-sided interval"
        " for one new unit like those fitted for that response in the candidate's block"
        " (Montgomery, Peck, and Vining, chapter 3).",
        "tests/test_study_effects_candidates_api.py::test_candidate_limit_uses_the_prediction_bounds",
        schema_paths=("EffectsCandidateLimit.verdict", "EffectsCandidateLimit.bounds"),
    ),
    "effects_factor_coding": ChoiceEntry.default(
        "Effects factor coding",
        _EXPERIMENT,
        _EFFECTS,
        "numeric_coding_from_design",
        2,
        "Code quantitative factors as numbers in central composite, Box–Behnken, and"
        " definitive screening designs, or when they have two non-center levels."
        " For other numeric factors, require an incomplete crossing and a categorical model"
        " that cannot be estimated on the design.",
        "tests/test_study_effects_numeric.py::test_numeric_center_runs_stay_in_the_fit",
        facts=("factor_kinds", "design_levels"),
        schema_paths=(
            "AnalysisPlanV1.factor_codings.coding",
            "AnalysisPlanRead.effects_factor_coding_suggestions.coding",
            "EffectsFit.factor_coding[numeric].kind",
            "EffectsFit.factor_coding[categorical].kind",
        ),
    ),
    "effects_lack_of_fit": ChoiceEntry.default(
        "Effects lack of fit",
        _FIXED,
        _EFFECTS,
        "pure_error_from_repeated_design_points",
        1,
        "Use the residual from an additive block and a mean for each fitted design point"
        " as pure error for the lack-of-fit and curvature tests.",
        "tests/test_study_effects_reference.py::test_fit_checks_match_the_reference",
        facts=("design_levels", "replicate_membership", "effect_residuals"),
    ),
    "effects_lenth_screening": ChoiceEntry.default(
        "Exploratory screening method",
        _FIXED,
        _EFFECTS,
        "lenth_screening",
        1,
        "Use Lenth (1989, Technometrics 31:469–473) for saturated orthogonal two-level fits"
        " with at least seven effects, the fermPlot minimum. Set s₀ to 1.5 times the median"
        " absolute effect, then estimate the pseudo standard error as 1.5 times the median"
        " of absolute effects below 2.5 times s₀. Use one third of the effect count as the"
        " degrees of freedom for both margins.",
        "tests/test_study_effects_screening.py::test_lenth_example_iv_matches_the_published_contrasts_and_margins",
        schema_paths=(
            "EffectsScreeningFit.kind",
            "EffectsScreeningFit.pseudo_df",
            "EffectsScreeningFit.pse",
            "EffectsScreeningFit.me",
            "EffectsScreeningFit.sme",
            "EffectsScreeningFit.log_pse",
            "EffectsScreeningFit.log_me",
            "EffectsScreeningFit.log_sme",
            "EffectsScreeningFit.effects.beyond_me",
            "EffectsScreeningFit.effects.beyond_sme",
        ),
    ),
    "effects_model_terms": ChoiceEntry.default(
        "Effects model terms",
        _EXPERIMENT,
        _EFFECTS,
        "effects_terms_suggested_from_design",
        5,
        "Effects suggests full quadratic for central composite and Box–Behnken designs"
        " when the model is estimable and has residual degrees of freedom."
        " Otherwise it suggests two-factor interactions when the design supports that fit,"
        " and main effects for screening designs.",
        "tests/test_study_effects_plan_api.py::test_model_suggestion_matches_the_fit",
        facts=("design_blocks_and_factors", "design_levels", "factor_kinds"),
        schema_paths=(
            "AnalysisPlanV1.effects_model",
            "AnalysisPlanV1.model_factor_ids",
            "AnalysisPlanV1.interaction_factor_ids",
            "AnalysisPlanRead.effects_model_suggestion.model",
            "AnalysisPlanRead.effects_model_suggestion.reason",
            "EffectsFit.model",
            "EffectsFit.screening",
            "EffectsScreeningFit.model",
        ),
    ),
    "effects_outlier_test": ChoiceEntry.default(
        "Effects outlier test",
        _FIXED,
        _EFFECTS,
        "effects_bonferroni_studentized_outlier",
        1,
        "Flag the run with the largest externally studentized residual when its"
        " Bonferroni-adjusted p-value across the fitted runs is below the test level.",
        (
            "tests/test_study_effects_oracle.py"
            "::test_a_planted_outlier_matches_the_reference_and_stays_in_the_fit"
        ),
        facts=("effect_residuals",),
    ),
    "effects_reference_level": ChoiceEntry.default(
        "Effects coefficient reference level",
        _FIXED,
        _EFFECTS,
        "effects_first_level",
        2,
        "Code categorical coefficients from the first level in numeric order if all are"
        " finite numbers, otherwise in text order.",
        _EFFECTS_MODEL_TEST,
        facts=("design_levels",),
    ),
    "effects_replicate_mean": ChoiceEntry.default(
        "Effects replicate aggregation",
        _FIXED,
        _EFFECTS,
        "effects_mean_on_analysis_scale",
        1,
        "Effects averages a replicate group's available values on the declared analysis scale.",
        "tests/test_study_effects.py::test_a_units_values_are_averaged_on_the_analysis_scale",
        facts=("replicate_membership", "response_scale"),
    ),
    "cohort_exclusion": ChoiceEntry.default(
        "Study summary and KPI cohort eligibility",
        _FIXED,
        frozenset({"summary", "board_figure", "effects_read"}),
        "summary_cohort_eligibility",
        1,
        "Summaries and KPIs exclude reference, archived, unplanned, blank, and unclassified runs.",
        "tests/test_response_foundation.py::test_summary_exclusion_accounting_is_disjoint_and_keeps_empty_blocks_visible",
        facts=("run_cohort_membership",),
    ),
    "effects_run_eligibility": ChoiceEntry.default(
        "Effects run eligibility",
        _FIXED,
        _EFFECTS,
        "effects_fit_cohort",
        1,
        "Exclude reference, archived, unplanned, blank, unclassified, and validation runs.",
        "tests/test_study_effects_units.py::test_runs_that_are_not_units_are_counted_by_reason_and_never_reach_the_fit",
        facts=("run_cohort_membership", "design_levels"),
    ),
    "effects_test_level_and_power": ChoiceEntry.default(
        "Analysis test level and power",
        _ORGANIZATION,
        frozenset({"effects_read", "response_results"}),
        "effects_test_level_and_power",
        1,
        "The initial convention uses a 5% test level for the detection threshold and"
        " 80% power at that level for the detectable effect.",
        _EFFECTS_MODEL_TEST,
        schema_paths=(
            "AnalysisConventionsV1.confidence_level",
            "AnalysisConventionsV1.power",
            "EffectsFit.test_level",
            "EffectsFit.power",
            "EffectsFit.effects.resolution_threshold",
            "EffectsFit.effects.detectable_effect",
            "EffectsScreeningFit.test_level",
        ),
    ),
    "effects_unresolved_is_not_no_difference": ChoiceEntry(
        "guarantee",
        "Report effects that fail the detection test as not detected",
        _FIXED,
        frozenset({"display", "board_figure"}),
        enforced_by=(
            (
                "frontend/src/features/experiments/__tests__/study-results-effects.test.tsx"
                "::reports an effect as not detected without claiming equivalence"
            ),
            (
                "tests/test_author_demo_boards.py"
                "::test_the_lead_report_states_an_unresolved_difference_and_cites_its_evidence"
            ),
        ),
    ),
    "run_design": ChoiceEntry(
        "declaration",
        "Design unit role, block, factor levels, and replicate kind",
        frozenset({"experiment"}),
        frozenset({"effects_read", "summary", "board_figure"}),
    ),
}
