import { z } from 'zod';
import { DatetimeSchema, DigestSchema, JsonValueSchema, UuidSchema } from './common.schema';
import { RetainedUnitSchema } from './prepared-study.schema';

const number = z.number();
const integer = number.int();
const text = z.string();
const label = text.nullable();
const labels = z.array(text);
const scale = z.enum(['raw', 'log']);
const strictInterval = { estimate: number, low: number, high: number };
const interval = { estimate: number, low: number.nullable(), high: number.nullable() };
const unit = { unit_id: text, unit_name: text };
const member = { ...unit, run_ids: z.array(UuidSchema) };
const cell = z.strictObject({ ...interval, levels: labels, units: integer, run: z.boolean() });
const fitCheck = z.strictObject({
  sum_of_squares: number.nullable(),
  df: integer.nullable(),
  f_statistic: number.nullable(),
  p_value: number.nullable(),
  reason: z
    .enum([
      'no_repeated_design_points',
      'no_pure_error_df',
      'zero_pure_error',
      'no_lack_of_fit_df',
      'curvature_not_applicable',
      'curvature_not_estimable',
      'split_plot',
    ])
    .nullable(),
});
const coding = z.discriminatedUnion('kind', [
  z.strictObject({ kind: z.literal('categorical') }),
  z.strictObject({ kind: z.literal('numeric'), center: text, half_range: text, unit: label }),
]);
const bounds = z.tuple([number, number]);
const runsPerUnit = z
  .tuple([integer.positive(), integer.positive()])
  .refine(([min, max]) => min <= max);
const support = z.strictObject({
  status: z.enum(['tested', 'untested', 'outside_range', 'hidden_extrapolation']),
  leverage: number,
  max_leverage: number,
  factors: labels.optional(),
  message: text.optional(),
});
const setting = { coded: z.record(text, z.union([text, number])), natural: z.record(text, text) };
const limit = {
  lower: number.nullable(),
  upper: number.nullable(),
  verdict: z.enum(['pass', 'fail', 'unknown']),
};
const candidatePrediction = z.strictObject({
  runs_per_unit: runsPerUnit.optional(),
  estimate: number,
  confidence: bounds.nullable(),
  prediction: bounds.nullable(),
  one_sided: bounds.nullable(),
  support,
  runs: z.literal(1),
  block: label,
});
const candidate = z.strictObject({
  ...setting,
  prediction: candidatePrediction,
  limits: z.array(
    z.strictObject({
      response_id: UuidSchema,
      label: text,
      unit: label,
      ...limit,
      bounds: bounds.nullable(),
      prediction: candidatePrediction.nullable(),
      reason: label,
    })
  ),
  on_leverage_boundary: z.boolean(),
  on_box_face: z.boolean(),
});
const confirmation = z.strictObject({
  ...setting,
  block: label,
  prediction: z.strictObject({ estimate: number, support, interval: bounds.nullable() }).nullable(),
  m: integer.nonnegative(),
  units: integer.nonnegative().nullable(),
  observed_runs_per_unit: runsPerUnit.optional(),
  grouped_units: z.boolean(),
  mean: number.nullable(),
  inside: z.boolean().nullable(),
  runs: z.array(
    z.strictObject({
      run_id: UuidSchema,
      run_name: text,
      value: number.nullable(),
      limits: z.array(z.strictObject(limit)),
    })
  ),
  reason: z
    .enum([
      'level_not_designed',
      'factor_units_differ',
      'undeclared_replicates',
      'replicate_group_inconsistent',
      'prediction_out_of_bounds',
      'no_current_values',
      'censored_result',
      'non_positive_response',
      'execution_block_not_fitted',
    ])
    .nullable(),
});

const projection = z.strictObject({
  levels: z.array(label).length(2),
  exactly_confounded: z.boolean(),
  shifts: z.array(
    z.strictObject({
      factor: label,
      level: label,
      second_factor: label.optional(),
      second_level: label.optional(),
      coefficient: number,
      correlation: number.nullable(),
    })
  ),
});
const mainAliases = z.strictObject({
  aliases: z.tuple([]),
  projections: z.array(projection.extend({ levels: z.array(label).length(1) })).optional(),
});
const squareAliases = z.strictObject({
  aliases: z.tuple([]),
  projections: z.array(projection.extend({ levels: z.tuple([z.null(), z.null()]) })).optional(),
});
const aliases = z.strictObject({
  aliases: z.array(
    z.strictObject({
      levels: z.array(label).length(2),
      with_factors: labels,
      with_levels: z.array(label),
      correlation: number,
      kind: z.enum(['full', 'partial']),
    })
  ),
  projections: z.array(projection).optional(),
});

const fit = z.strictObject({
  model_version: integer,
  model: z.enum(['main_effects', 'two_factor_interactions', 'full_quadratic']),
  scale,
  comparison_family: z.enum(['by_factor', 'each_effect_alone']),
  best_levels: z.record(text, text).optional(),
  ranking_limits: z
    .record(
      text,
      z.strictObject({
        verdicts: z.record(text, limit.verdict),
        reason: z.enum(['all_levels_failed', 'one_eligible_level']).nullable(),
      })
    )
    .optional(),
  test_level: number,
  power: number,
  screening: z.boolean(),
  factors: labels,
  setting_factors: labels.optional(),
  factor_coding: z.record(text, coding),
  numeric_factor_units: z.record(text, label),
  design_points: z.array(
    z.strictObject({
      unit_id: text,
      block: label,
      whole_plot_label: text.optional(),
      center: z.boolean(),
      levels: labels,
      coded: z.array(z.union([number, text])),
    })
  ),
  residual_sd: number,
  residual_df: integer,
  residual_sum_of_squares: number,
  whole_plot_error: z.strictObject({ sum_of_squares: number, df: integer }).optional(),
  terms: z.array(
    z.strictObject({
      factors: labels,
      sum_of_squares: number,
      numerator_df: integer,
      denominator_df: integer,
      error_stratum: z.enum(['whole_plot', 'sub_plot']).optional(),
      f_statistic: number.nullable(),
      p_value: number.nullable(),
      resolved: z.boolean().nullable(),
    })
  ),
  omitted_main_effects: z
    .array(mainAliases.extend({ factors: labels.length(1), planned: mainAliases.optional() }))
    .optional(),
  omitted_squares: z
    .array(
      squareAliases.extend({
        factors: labels.length(2).refine(([a, b]) => a === b),
        planned: squareAliases.optional(),
      })
    )
    .optional(),
  omitted_interactions: z.array(
    aliases.extend({ factors: labels.length(2), planned: aliases.optional() })
  ),
  cells: z.array(cell),
  interaction_means: z.array(z.strictObject({ factors: labels.length(2), cells: z.array(cell) })),
  margins: z.array(z.strictObject({ ...interval, factor: label, level: label })),
  effects: z.array(
    z.strictObject({
      ...interval,
      factor: label,
      level: label,
      reference: label,
      standard_error: number.optional(),
      resolution_threshold: number.nullable(),
      detectable_effect: number.nullable(),
      resolved: z.boolean().nullable(),
      adjustment: z.enum(['dunnett', 'hsu', 'tukey_kramer', 'pointwise']).optional(),
      priority: z.enum(['primary', 'secondary']).optional(),
      best_vs_runner_up: z.boolean().optional(),
      best_call: z.enum(['best', 'not_best', 'could_be_best']).optional(),
    })
  ),
  equivalence: z.array(
    z.strictObject({
      target: z.strictObject({
        response_id: UuidSchema,
        factor_id: UuidSchema,
        level: text,
        reference_level: text,
        low: number.optional(),
        high: number.optional(),
        ratio_low: number.optional(),
        ratio_high: number.optional(),
      }),
      factor: label,
      after_results: z.boolean(),
      result: z
        .strictObject({
          ...strictInterval,
          interval_level: number,
          p_value: number,
          verdict: z.enum(['equivalent', 'not_shown_equivalent']),
        })
        .nullable(),
    })
  ),
  units: z.array(
    z.strictObject({
      ...member,
      response: number,
      value_count: integer,
      standardised_residual: number.nullable(),
    })
  ),
  left_out: z.array(z.strictObject({ ...member, reason: z.literal('missing_response') })),
  outlier_test: z.discriminatedUnion('kind', [
    z.strictObject({
      ...unit,
      kind: z.literal('tested'),
      studentized_residual: number,
      df: integer,
      p_value: number,
      adjusted_p_value: number,
      significance_level: number,
      flagged: z.boolean(),
    }),
    z.strictObject({
      kind: z.literal('unavailable'),
      reason: z.enum([
        'insufficient_residual_df',
        'zero_residual_sum_of_squares',
        'exact_fit_without_one_unit',
        'no_defined_residuals',
        'split_plot',
      ]),
    }),
  ]),
  fit_checks: z.strictObject({ pure_error: fitCheck, lack_of_fit: fitCheck, curvature: fitCheck }),
  canonical_analysis: z
    .strictObject({
      classification: z.enum(['maximum', 'minimum', 'saddle', 'ridge']),
      eigenvalues: z.array(number),
      surfaces: z.array(
        z.strictObject({
          levels: labels,
          stationary_point: z
            .array(
              z.strictObject({
                factor: text,
                coded: number,
                natural: text,
                in_range: z.boolean(),
              })
            )
            .nullable(),
        })
      ),
    })
    .nullable(),
  fitted_grid: z
    .strictObject({
      factors: z.array(text).min(1).max(2),
      axes: z.array(z.array(number)),
      estimates: z.array(number.nullable()),
    })
    .optional(),
  warnings: z.array(
    z.enum([
      'lack_of_fit_resolved',
      'curvature_resolved',
      'blocks_differ',
      'collinear_design',
      'no_measurable_residual_variation',
    ])
  ),
  collinear_factors: labels.optional(),
  supported_region: z
    .strictObject({
      tested_ranges: z.record(text, bounds),
      tested_combinations: z.array(z.record(text, text)),
      max_leverage: number,
    })
    .optional(),
  candidates: z.array(candidate).optional(),
  candidate_refusal: z
    .strictObject({
      reason: z.enum([
        'execution_block_required',
        'limited_response_not_fitted',
        'no_feasible_setting',
        'prediction_interval_too_wide',
        'prediction_out_of_bounds',
        'split_plot_candidate_search',
        'exploratory_model',
      ]),
      response_labels: labels,
      response_runs_per_unit: z.array(runsPerUnit.nullable()).optional(),
      limited_response_ids: z.array(UuidSchema).optional(),
      blocks: labels.optional(),
      out_of_bounds_blocks: labels.optional(),
    })
    .optional(),
  confirmations: z.array(confirmation).optional(),
  blocks_differ: z
    .strictObject({
      difference: number.nullable(),
      ratio: number.nullable(),
      residual_sd_multiple: number.nullable(),
    })
    .optional(),
});

const screeningFit = fit
  .pick({
    model_version: true,
    model: true,
    scale: true,
    test_level: true,
    omitted_interactions: true,
  })
  .extend({
    kind: z.literal('exploratory'),
    residual_df: z.literal(0),
    effect_count: integer,
    planned_units: integer.optional(),
    fitted_units: integer.optional(),
    pseudo_df: number,
    pse: number,
    me: number,
    sme: number,
    log_pse: number.optional(),
    log_me: number.optional(),
    log_sme: number.optional(),
    effects: z.array(
      z.strictObject({
        term: text,
        effect: number,
        abs_effect: number,
        plotting_position: number,
        beyond_me: z.boolean(),
        beyond_sme: z.boolean(),
        log_effect: number.optional(),
        log_abs_effect: number.optional(),
      })
    ),
  });

const choice = z.strictObject({
  key: text,
  value: JsonValueSchema,
  non_default: z.boolean(),
  origin: z.discriminatedUnion('kind', [
    z.strictObject({ kind: z.literal('guarantee') }),
    z.strictObject({
      kind: z.literal('default'),
      rule_id: text,
      rule_version: integer,
      facts: z.array(z.strictObject({ name: text, value: JsonValueSchema })),
    }),
    z.strictObject({ kind: z.literal('convention'), version: integer }),
    z.strictObject({
      kind: z.literal('person'),
      actor: text,
      principal_id: UuidSchema,
      time: DatetimeSchema,
      level: z.enum(['organisation', 'experiment', 'run', 'response', 'view']),
      analysis_plan_revision: integer.optional(),
    }),
  ]),
});

const refusal = z.strictObject({
  reason: z.enum([
    'analysis_plan_missing',
    'model_factor_unavailable',
    'no_factors',
    'replicate_group_inconsistent',
    'factor_units_differ',
    'undeclared_replicates',
    'non_finite_response',
    'non_positive_response',
    'single_level_factor',
    'empty_cell',
    'no_residual_degrees_of_freedom',
    'rank_deficient',
    'collinear_design',
    'omitted_factor_confounded',
    'interaction_not_estimable',
    'comparison_family_too_large',
    'split_plot_whole_factor_varies',
    'split_plot_unequal_size',
    'split_plot_missing_unit',
    'split_plot_factor_strata',
    'split_plot_requires_all_factors',
    'split_plot_with_blocks',
    'split_plot_unbalanced_treatments',
    'split_plot_no_error_df',
    'split_plot_quadratic_not_estimable',
  ]),
  unit_id: label,
  unit_name: label,
  replicate_group: label,
  factors: labels,
  levels: z.array(label),
  units: z.array(label),
});

const outcome = {
  response_id: UuidSchema,
  label: text,
  scale,
  output_unit: RetainedUnitSchema.nullable(),
  analysis_plan_revision: integer,
  convention_version: integer,
  choices: z.array(choice),
  inputs_digest: DigestSchema.nullable(),
  exclusions: z.record(text, integer.positive()),
  withheld: z.null(),
  not_current: z.tuple([]),
};

export const EffectsEvidenceSchema = z.discriminatedUnion('outcome', [
  z.strictObject({
    ...outcome,
    outcome: z.literal('fitted'),
    fit: z.union([fit, screeningFit]),
    refusal: z.null(),
  }),
  z.strictObject({ ...outcome, outcome: z.literal('refused'), fit: z.null(), refusal }),
]);
