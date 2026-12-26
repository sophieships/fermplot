import type {
  EffectsFit,
  EffectsPrediction,
  EffectsScreeningFit,
  ResponseSummary,
} from '@/lib/api/endpoints/study-results';
import { compareDecimal, limitComparisons } from '@/lib/compare-decimal';
import {
  comparisonFormatter,
  type MeasurementFormatter,
  type PrintedComparison,
  printsComparison,
} from '@/lib/format-measurement';

type Value = number | null | undefined;
type Candidate = NonNullable<EffectsFit['candidates']>[number];
type Forecast = {
  prediction: EffectsPrediction['prediction'] | Candidate['prediction'];
  limit?: EffectsPrediction['limit'] | Candidate['limits'][number];
};

type OrderOptions = {
  order?: (left: number, right: number) => number;
};
type Interval = { estimate: number; low: Value; high: Value };
type Confirmation = NonNullable<EffectsFit['confirmations']>[number];
type Scale = EffectsFit['scale'];
type Effect = EffectsFit['effects'][number];
type ScreeningEffect = EffectsScreeningFit['effects'][number];
type Equivalence = Pick<EffectsFit['equivalence'][number], 'target' | 'result'>;

const NO_CHANGE = { lower: 1 };

const present = (values: readonly Value[]) => values.filter((value) => value != null);

const isStored = ({ values, compare, decided }: PrintedComparison) =>
  compare(...values) === decided;

/** Keep values printed together in the order used to compare them. */
export function orderComparisons(
  values: readonly Value[],
  { order = (left, right) => left - right }: OrderOptions = {}
): PrintedComparison[] {
  const ordered = present(values).sort(order);
  const steps = (items: readonly number[]) =>
    ordered.slice(1).map((_, index) => Math.sign(order(items[index + 1], items[index])));
  const stored = steps(ordered);
  return [
    {
      values: ordered,
      compare: (...printed) => steps(printed).filter((step, i) => step === stored[i]).length,
    },
  ];
}

/** An estimate inside the interval printed for it. */
export function intervalFormatter({ estimate, low, high }: Interval) {
  return comparisonFormatter(orderComparisons([estimate, low, high]));
}

/** A prediction, every interval and limit that can stand beside it, and an observed value. */
export function predictionComparisons(
  { prediction, limit }: Forecast,
  observed: number | null = null
): PrintedComparison[] {
  const values = [
    prediction?.estimate,
    observed,
    ...(prediction?.confidence ?? []),
    ...(prediction?.prediction ?? []),
    ...(prediction?.one_sided ?? []),
    ...(limit?.bounds ?? []),
  ];
  return [...orderComparisons(values), ...limitComparisons(values, limit)];
}

/** The mean of held-out runs against its forecast, and every value against the limit. */
export function confirmationComparisons({
  mean,
  prediction,
  runs,
}: Confirmation): PrintedComparison[] {
  const values = [
    mean,
    prediction?.estimate,
    ...(prediction?.interval ?? []),
    ...runs.map((run) => run.value),
  ];
  return [...orderComparisons(values), ...limitComparisons(values, runs[0]?.limits[0])];
}

/** Zero residual error gives an interval of no width, and p = 0.5 only for contact with a margin. */
export function onMargin({ low, high, p_value }: NonNullable<Equivalence['result']>): boolean {
  return low === high && p_value === 0.5;
}

/**
 * Whether a ratio interval is inside its margin. Its logs must be inside too, and an end can round
 * across its bound without them. A raw verdict compares the stored ends.
 */
export function equivalenceDecisions({ target, result }: Equivalence): PrintedComparison[] {
  const { ratio_low, ratio_high } = target;
  if (!result || onMargin(result) || ratio_low == null || ratio_high == null) return [];
  return [
    {
      values: [result.low, result.high],
      compare: (low, high) => Number(ratio_low < low && high < ratio_high),
      decided: Number(result.verdict === 'equivalent'),
    },
  ];
}

export function equivalenceComparisons({ target, result }: Equivalence): PrintedComparison[] {
  if (!result) return [];
  const { estimate, low, high } = result;
  const values = [estimate, low, high];
  const { ratio_low } = target;
  const bounds = { lower: ratio_low ?? target.low, upper: target.ratio_high ?? target.high };
  const hidden = equivalenceDecisions({ target, result }).filter((item) => !isStored(item));
  // The end nearest its bound is the one that rounded across it. The other keeps its side.
  const nearest = low / bounds.lower! < bounds.upper! / high ? low : high;
  const sided = hidden.length ? values.filter((value) => value !== nearest) : values;
  return [
    ...(onMargin(result)
      ? [{ values: [estimate], compare: (printed: number) => Number(printed === estimate) }]
      : []),
    ...orderComparisons(values),
    ...limitComparisons(sided, bounds),
    ...(ratio_low == null ? [] : limitComparisons(values, NO_CHANGE)),
    ...hidden,
  ];
}

const bySize = (left: number, right: number) => Math.abs(left) - Math.abs(right);

/** How far each ratio is from 1. Their exact product decides across 1, where 1 / ratio can round. */
function byRatioSize(left: number, right: number) {
  if (left >= 1 && right >= 1) return left - right;
  if (left < 1 && right < 1) return right - left;
  const [a, b] = [left, right].map((value) => {
    const [mantissa, exponent] = value.toExponential().split('e');
    const [whole, fraction = ''] = mantissa.split('.');
    return { digits: BigInt(whole + fraction), power: Number(exponent) - fraction.length };
  });
  const product = compareDecimal(`${a.digits * b.digits}e${a.power + b.power}`, '1');
  return left < 1 ? -product : product;
}

const sizeOrder = (scale: Scale) => (scale === 'log' ? byRatioSize : bySize);

/** Logs decide a ratio, and each ratio is rounded alone, so the stored pair can disagree. */
function marginDecision(
  size: number,
  margin: number | null,
  beyond: boolean,
  scale: Scale
): PrintedComparison[] {
  if (margin === null) return [];
  const order = sizeOrder(scale);
  return [
    {
      values: [size, margin],
      compare: (left, right) => Number(order(left, right) > 0),
      decided: Number(beyond),
    },
  ];
}

/** Whether an effect is detected, as its threshold and its interval each show it. */
export function effectDecisions(
  { estimate, low, high, resolution_threshold, resolved, best_call }: Effect,
  scale: Scale
): PrintedComparison[] {
  const noChange = scale === 'log' ? 1 : 0;
  return [
    ...marginDecision(estimate, resolution_threshold, resolved, scale),
    {
      values: [low, high],
      // Hsu's interval settles a level by ending on no change instead of excluding it.
      compare: best_call
        ? (left, right) => Number((left === noChange) !== (right === noChange))
        : (left, right) => Number(left > noChange || right < noChange),
      decided: Number(resolved),
    },
  ];
}

/** An effect, its interval, and the sizes that count as detected and as detectable. */
export function effectComparisons(effect: Effect, scale: Scale): PrintedComparison[] {
  const { estimate, low, high, resolution_threshold, detectable_effect, resolved } = effect;
  const thresholds = [resolution_threshold, detectable_effect];
  const sizes = marginDecision(estimate, resolution_threshold, resolved, scale).every(isStored)
    ? [[estimate, ...thresholds]]
    : [[estimate, detectable_effect], thresholds];
  return [
    ...orderComparisons([estimate, low, high]),
    ...sizes.flatMap((values) => orderComparisons(values, { order: sizeOrder(scale) })),
    ...(scale === 'log' ? limitComparisons([estimate, low, high, ...thresholds], NO_CHANGE) : []),
    ...effectDecisions(effect, scale).filter((decision) => !isStored(decision)),
  ];
}

/** Whether a term is beyond the margin of error, as its effect and its magnitude each show it. */
export function screeningDecisions(
  { effect, abs_effect, beyond_me }: ScreeningEffect,
  { me, scale }: EffectsScreeningFit
): PrintedComparison[] {
  return [effect, abs_effect].flatMap((value) => marginDecision(value, me, beyond_me, scale));
}

/** Every screened effect and its magnitude, against both margins of error printed beside them. */
export function screeningComparisons({
  effects,
  me,
  sme,
  scale,
}: EffectsScreeningFit): PrintedComparison[] {
  const order = sizeOrder(scale);
  const decisions = effects.flatMap(({ effect, abs_effect, beyond_me, beyond_sme }) =>
    [effect, abs_effect].flatMap((value) => [
      ...marginDecision(value, me, beyond_me, scale),
      ...marginDecision(value, sme, beyond_sme, scale),
    ])
  );
  const values = effects.flatMap(({ effect, abs_effect }) => [effect, abs_effect]);
  return [
    ...decisions.flatMap((decision) =>
      isStored(decision) ? orderComparisons(decision.values, { order }) : [decision]
    ),
    ...orderComparisons([me, sme], { order }),
    ...(scale === 'log' ? limitComparisons([...values, me, sme], NO_CHANGE) : []),
  ];
}

/** Marks a decision that the numbers printed for it contradict at every precision. */
export function decisionNote(
  format: MeasurementFormatter,
  decisions: readonly PrintedComparison[]
): string {
  return decisions.every((decision) => printsComparison(format, decision))
    ? ''
    : ' · Decided before rounding';
}

/** Blocks are reported as different only when they differ by more than the residual SD. */
export function blockSpreadComparisons(spread: EffectsFit['blocks_differ']): PrintedComparison[] {
  return limitComparisons([spread?.ratio, spread?.residual_sd_multiple], NO_CHANGE);
}

/** Every run value and statistic of a response declared within a range, against that range. */
export function rangeComparisons({
  response: { objective, range_low, range_high },
  overall,
  blocks,
  factor,
  members,
  plot,
}: ResponseSummary): PrintedComparison[] {
  if (objective !== 'within_range') return [];
  const statistics = [overall, ...blocks, ...(factor?.groups ?? [])].flatMap((cohort) => [
    cohort.statistics,
    ...cohort.roles.map((role) => role.statistics),
  ]);
  const values = [
    ...members.map((member) => member.value),
    ...(plot?.points ?? []).map((point) => point.value),
    ...statistics.flatMap(({ minimum, median, maximum, mean }) => [minimum, median, maximum, mean]),
  ];
  return limitComparisons(values, { lower: range_low, upper: range_high });
}
