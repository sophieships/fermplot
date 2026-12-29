import type {
  EffectsFit,
  EffectsPrediction,
  EffectsRefusal,
  EffectsRefusalReason,
  ResponseEffects,
  WithheldReason,
} from '@/lib/api/endpoints/study-results';
import { compareDecimal, levelDecimal } from '@/lib/compare-decimal';
import { formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { blockLabel } from '@/lib/results-display';
import { humanizeCode } from '@/lib/status';

export const SCALE_LABELS: Record<ResponseEffects['scale'], string> = {
  raw: 'Raw scale · arithmetic mean',
  log: 'Log scale · geometric mean',
};

export const POINTWISE_COVERAGE =
  'Pointwise coverage applies to prespecified settings. Confirm search winners independently.';

export function predictionScale(scale: ResponseEffects['scale']) {
  return `${SCALE_LABELS[scale]} · Bounds assume equal variance on this scale.`;
}

export const WITHHELD_TEXT: Record<WithheldReason, string> = {
  responses_not_current: 'Fit withheld',
  no_current_values: 'No values yet',
  censored_response: 'Censored response',
  method_not_runnable: 'Method not runnable',
};

function cellText(refusal: EffectsRefusal): string {
  if (!refusal.factors.length) return `block ${blockLabel(refusal.levels[0] ?? null)}`;
  return refusal.factors
    .map((factor, index) => `${factor} ${refusal.levels[index] ?? NO_VALUE}`)
    .join(' and ');
}

const REFUSAL_TEXT: Record<
  EffectsRefusalReason,
  (refusal: EffectsRefusal, unit: string, choices: ResponseEffects['choices']) => string
> = {
  model_factor_unavailable: () =>
    'A selected factor is no longer active. Revise the model to use active factors.',
  analysis_plan_missing: () => 'This experiment has no analysis plan revision.',
  undeclared_replicates: (_, unit) =>
    `Run ${unit} has no replicate kind, or is Grouped with no replicate group. In Experiment design, Units, set the Replicate kind of its unit to Independent, or to Grouped with a Replicate group.`,
  replicate_group_inconsistent: (refusal) =>
    `The units in replicate group ${refusal.replicate_group ?? NO_VALUE} do not have the same block and the same planned factor values. In Experiment design, give every unit in the group the same block and the same planned values.`,
  factor_units_differ: (refusal) =>
    `${termLabel(refusal.factors)} mixes ${refusal.units.map((unit) => unit ?? 'dimensionless values').join(' and ')} in its planned levels. Use one unit for all planned levels.`,
  no_factors: () => 'The study has no active factor to model. Add a factor to the design.',
  single_level_factor: (refusal) =>
    `${termLabel(refusal.factors)} has only one planned level, so it has no effect to estimate. Plan at least two levels.`,
  empty_cell: (refusal) => `No unit with a value is at ${cellText(refusal)}.`,
  no_residual_degrees_of_freedom: () =>
    'Too few units have a value to estimate run-to-run variation once every term is fitted. Add replicate units.',
  rank_deficient: (refusal) =>
    `The design cannot estimate ${termLabel(refusal.factors)} separately from earlier terms.`,
  collinear_design: (refusal) =>
    `Severe collinearity prevents reliable estimates for ${refusal.factors.join(', ')}.`,
  omitted_factor_confounded: (refusal, _, choices) => {
    const terms = choices.find((choice) => choice.key === 'effects_model_terms')?.value;
    const model = terms && typeof terms === 'object' && 'model' in terms ? terms.model : terms;
    const advice =
      model === 'two_factor_interactions' || model === 'full_quadratic'
        ? 'Try fitting main effects only or add runs that vary the factors independently.'
        : 'Add runs that vary them independently.';
    return `The runs cannot separate the selected effects from the excluded factors (${refusal.factors.join(', ')}). ${advice}`;
  },
  interaction_not_estimable: (refusal) =>
    `The design cannot estimate the ${termLabel(refusal.factors)} interaction in the requested model.`,
  comparison_family_too_large: () =>
    'The response has too many correlated level comparisons to compute its adjusted intervals.',
  split_plot_whole_factor_varies: (refusal) =>
    `${termLabel(refusal.factors)} varies within a whole plot.`,
  split_plot_unequal_size: () => 'Whole plots have different numbers of planned units.',
  split_plot_missing_unit: () =>
    'Every whole plot needs a label and a unit with a response at each sub-plot setting.',
  split_plot_factor_strata: () =>
    'Mark every active factor as whole plot or sub-plot, with at least one of each.',
  split_plot_requires_all_factors: () =>
    'Split-plot models require every active factor. Select all factors in the analysis plan.',
  split_plot_with_blocks: () => 'Split plots cannot also use additive blocks.',
  split_plot_unbalanced_treatments: () =>
    'Every treatment combination needs equal replication within its stratum.',
  split_plot_no_error_df: () => 'Both strata need error degrees of freedom.',
  split_plot_quadratic_not_estimable: () =>
    'The split-plot design cannot estimate the requested quadratic.',
  non_finite_response: (refusal, unit) =>
    refusal.unit_name
      ? `${unit} has a value that is not a finite number.`
      : 'The fitted results exceed the supported numeric range.',
  non_positive_response: (_, unit) =>
    `${unit} has a value at or below zero, which the log scale cannot take.`,
};

export function refusalText({ refusal, choices }: ResponseEffects): string {
  return refusal && Object.hasOwn(REFUSAL_TEXT, refusal.reason)
    ? REFUSAL_TEXT[refusal.reason](refusal, refusal.unit_name ?? NO_VALUE, choices)
    : 'The fit was refused.';
}

export function responseStatus({ outcome, fit, refusal, withheld }: ResponseEffects) {
  if (outcome === 'fitted' && fit) {
    return 'kind' in fit ? 'Exploratory screening' : 'Fitted';
  }
  if (outcome === 'refused' && refusal) return `Refused · ${humanizeCode(refusal.reason)}`;
  if (outcome === 'withheld' && withheld && Object.hasOwn(WITHHELD_TEXT, withheld)) {
    const reason =
      withheld === 'responses_not_current' ? 'Results not current' : WITHHELD_TEXT[withheld];
    return `Withheld · ${reason}`;
  }
  return 'Unavailable';
}

/** Four decimals, or as many as keep `value` on its own side of the test level. */
export function formatPValue(value: number, level: number): string {
  if (value < 0.0001) return '< 0.0001';
  let decimals = 4;
  while (Math.sign(Number(value.toFixed(decimals)) - level) !== Math.sign(value - level)) {
    decimals += 1;
  }
  return value.toFixed(decimals);
}

export const percent = (fraction: number) => `${formatMeasurementValue(100 * fraction)}%`;

export type RunsPerUnit = NonNullable<EffectsPrediction['prediction']>['runs_per_unit'];

export function fittedRunsPerUnit(fit: EffectsFit): RunsPerUnit {
  const sizes = fit.units.map((unit) => unit.value_count);
  return sizes.length ? [Math.min(...sizes), Math.max(...sizes)] : undefined;
}

export function unitSizeText([min, max]: NonNullable<RunsPerUnit>) {
  if (max === 1) return '1 run per unit';
  return `${min === max ? min : `${min}–${max}`} runs per unit`;
}

export function predictionTarget(sizes: RunsPerUnit, observedUnits?: number) {
  const noun = sizes && sizes[0] > 1 ? 'group average' : sizes?.[1] === 1 ? 'run' : 'unit';
  const target =
    observedUnits === undefined
      ? `one new ${noun}`
      : observedUnits === 1
        ? `one ${noun}`
        : `the mean of ${observedUnits} ${noun}s`;
  if (!sizes || sizes[1] === 1) return target;
  if (sizes[0] !== sizes[1]) return `${target} (fit uses ${unitSizeText(sizes)})`;
  return `${target} (${sizes[0]} runs${observedUnits && observedUnits > 1 ? ' each' : ''})`;
}

export function singleRunWarning(sizes: RunsPerUnit) {
  if (!sizes) {
    return 'This check uses one run. The original prediction did not record the number of runs per unit.';
  }
  return sizes[1] === 1 ? null : `This check uses one run. The fit used ${unitSizeText(sizes)}.`;
}

export function comparisonWarning(
  group: NonNullable<EffectsFit['confirmations']>[number],
  sizes: RunsPerUnit
) {
  if (group.inside === null || group.units === null) return null;
  if (group.m === 1) return singleRunWarning(sizes);
  let observed = group.observed_runs_per_unit;
  if (!observed && group.units === 1) observed = [group.m, group.m];
  if (!observed && group.units === group.m) observed = [1, 1];
  if (!observed || !sizes) return 'Runs per unit were not recorded for this comparison.';
  const uneven = observed[0] !== observed[1] || sizes[0] !== sizes[1];
  if (!uneven && observed[0] === sizes[0]) return null;
  return `Unit sizes ${uneven ? 'vary' : 'differ'} · Observed ${unitSizeText(observed)} · Fitted ${unitSizeText(sizes)}`;
}

export function termLabel(factors: readonly string[]) {
  if (factors.length === 2 && factors[0] === factors[1]) return `${factors[0]}²`;
  return factors.length ? factors.join(' × ') : 'Block';
}

export function settingFactors(fit: EffectsFit) {
  return fit.setting_factors ?? fit.factors;
}

// The fitted model breaks ties by Unicode code point, independently of the browser locale.
function compareLabel(a: string, b: string): number {
  let offset = 0;
  for (const character of a) {
    const other = b.codePointAt(offset);
    if (other === undefined) return 1;
    const difference = character.codePointAt(0)! - other;
    if (difference) return difference;
    offset += character.length;
  }
  return a.length - b.length;
}

export function factorLevels(fit: EffectsFit, factor: string) {
  const levels = fit.margins.flatMap((margin) =>
    margin.factor === factor && margin.level !== null ? [margin.level] : []
  );
  if (levels.length) return levels;
  // Excluded factors still define the observed settings for plots and prediction.
  const index = settingFactors(fit).indexOf(factor);
  const planned = new Set(fit.design_points.map((point) => point.levels[index]));
  const numbers: { label: string; value: string }[] = [];
  for (const label of planned) {
    const value = levelDecimal(label);
    if (value === null) return [...planned].sort(compareLabel);
    numbers.push({ label, value });
  }
  return numbers
    .sort((a, b) => compareDecimal(a.value, b.value) || compareLabel(a.label, b.label))
    .map(({ label }) => label);
}
