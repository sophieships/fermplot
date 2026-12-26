import type {
  EffectsFit,
  EffectsPrediction,
  ResponseEffects,
  WithheldReason,
} from '@/lib/api/endpoints/study-results';
import { compareDecimal, levelDecimal } from '@/lib/compare-decimal';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';

export const WITHHELD_TEXT: Record<WithheldReason, string> = {
  responses_not_current: 'Fit withheld',
  no_current_values: 'No values yet',
  censored_response: 'Censored response',
  method_not_runnable: 'Method not runnable',
};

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
