import type {
  EffectsFit,
  EffectsPrediction,
  EffectsScreeningFit,
  ResponseSummary,
} from '@/lib/api/endpoints/study-results';
import { compareDecimal, compareDistance, limitComparisons } from '@/lib/compare-decimal';
import {
  comparisonFormatter,
  type MeasurementFormatter,
  orderComparisons,
  type PrintedComparison,
  printsComparison,
} from '@/lib/format-measurement';
import { settingFactors } from './effects-display';

type Value = number | null | undefined;
type Candidate = NonNullable<EffectsFit['candidates']>[number];
type Forecast = {
  prediction: EffectsPrediction['prediction'] | Candidate['prediction'];
  limit?: EffectsPrediction['limit'] | Candidate['limits'][number];
};

type Interval = { estimate: number; low: Value; high: Value };
type Confirmation = NonNullable<EffectsFit['confirmations']>[number];
type Scale = EffectsFit['scale'];
type Effect = EffectsFit['effects'][number];
type ScreeningEffect = EffectsScreeningFit['effects'][number];
type BlockSpread = NonNullable<EffectsFit['blocks_differ']>;
type Surface = NonNullable<EffectsFit['canonical_analysis']>['surfaces'][number];
type StationaryCoordinate = NonNullable<Surface['stationary_point']>[number];
type Equivalence = Pick<EffectsFit['equivalence'][number], 'target' | 'result'>;

const NO_CHANGE = { lower: 1 };

const isStored = ({ values, compare, decided }: PrintedComparison) =>
  compare(...values) === decided;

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

const marginBounds = ({ low, high, ratio_low, ratio_high }: Equivalence['target']) => ({
  lower: ratio_low ?? low,
  upper: ratio_high ?? high,
});

/**
 * Whether the reported TOST interval is strictly inside its margin. The logs of a ratio must be
 * inside too, and the result does not say which end failed, so a negative verdict can stand beside
 * two ends that are inside.
 */
export function insideMargin({ target, result }: Equivalence): boolean {
  const { lower, upper } = marginBounds(target);
  return (
    result != null && lower != null && upper != null && lower < result.low && result.high < upper
  );
}

export function equivalenceComparisons({ target, result }: Equivalence): PrintedComparison[] {
  if (!result) return [];
  const { estimate, low, high } = result;
  const values = [estimate, low, high];
  return [
    ...(onMargin(result)
      ? [{ values: [estimate], compare: (printed: number) => Number(printed === estimate) }]
      : []),
    ...orderComparisons(values),
    ...limitComparisons(values, marginBounds(target)),
    ...(target.ratio_low == null ? [] : limitComparisons(values, NO_CHANGE)),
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
  if (low === null || high === null || resolved === null) return [];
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
  if (low === null || high === null || resolved === null) {
    return scale === 'log' ? limitComparisons([estimate], NO_CHANGE) : [];
  }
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

/** Every screened effect and its magnitude, against both margins of error printed beside them. */
export function screeningComparisons({
  effects,
  me,
  sme,
  scale,
}: EffectsScreeningFit): PrintedComparison[] {
  const order = sizeOrder(scale);
  const values = effects.flatMap(({ effect, abs_effect }) => [effect, abs_effect]);
  const decisions = effects.flatMap(({ effect, abs_effect, beyond_me, beyond_sme }) =>
    [effect, abs_effect].flatMap((value) => [
      ...marginDecision(value, me, beyond_me, scale),
      ...marginDecision(value, sme, beyond_sme, scale),
    ])
  );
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

/** The decisions on a screened effect that its printed numbers contradict, by margin. */
export function screeningNotes(
  format: MeasurementFormatter,
  effect: ScreeningEffect,
  { me, sme, scale }: EffectsScreeningFit
) {
  const note = (margin: number, beyond: boolean) => {
    const decisions = [effect.effect, effect.abs_effect].flatMap((value) =>
      marginDecision(value, margin, beyond, scale)
    );
    const text = decisionNote(format, decisions);
    return text && `${beyond ? 'Yes' : 'No'}${text}`;
  };
  return { me: note(me, effect.beyond_me), sme: note(sme, effect.beyond_sme) };
}

/** Blocks are reported as different only when they differ by more than the residual SD. */
export function blockSpreadComparisons(
  spread: BlockSpread | null | undefined,
  residualSd: Value
): PrintedComparison[] {
  return [
    ...orderComparisons([spread?.difference, residualSd]),
    ...limitComparisons([spread?.ratio, spread?.residual_sd_multiple], NO_CHANGE),
  ];
}

/** The block difference, its multiple and the residual SD of a fit, which print apart. */
export function blockSpreadFormatter({ blocks_differ, residual_sd }: EffectsFit) {
  return comparisonFormatter(blockSpreadComparisons(blocks_differ, residual_sd));
}

/** Blocks that differ on the log scale can have a ratio that is stored as 1. */
export function blockSpreadText(
  { difference, ratio }: BlockSpread,
  format: MeasurementFormatter,
  unit?: string
): string {
  if (ratio === null) return format(difference, unit);
  return ratio === 1 ? 'a factor that rounds to 1' : `a factor of ${format(ratio)}`;
}

/** Test the side of each range before converting the planned decimal to a number. */
export function coordinateComparisons(
  { factor, coded, natural }: StationaryCoordinate,
  fit: EffectsFit
): PrintedComparison[] {
  const index = settingFactors(fit).indexOf(factor);
  // The two signs distinguish below, on the low end, interior, on the high end and above.
  const side = (value: number | string, levels: readonly (number | string)[]) => {
    const compare = (printed: number | string) => {
      const sides = levels.map((level) => compareDecimal(String(printed), String(level)));
      return Math.min(...sides) + Math.max(...sides);
    };
    return { values: [Number(value)], compare, decided: compare(value) };
  };
  return [
    side(
      coded,
      fit.design_points.map((point) => point.coded[index])
    ),
    side(
      natural,
      fit.design_points.map((point) => point.levels[index])
    ),
  ];
}

/**
 * Every run value and statistic of a response against its declared range or target, and ranked runs
 * in their order.
 */
export function summaryComparisons({
  response: { objective, target_value, range_low, range_high },
  overall,
  blocks,
  factor,
  members,
  plot,
}: ResponseSummary): PrintedComparison[] {
  const target = objective === 'target' ? target_value : null;
  const range = objective === 'within_range' ? { lower: range_low, upper: range_high } : null;
  const statistics = [overall, ...blocks, ...(factor?.groups ?? [])].flatMap((cohort) => [
    cohort.statistics,
    ...cohort.roles.map((role) => role.statistics),
  ]);
  const values = [
    ...members.map((member) => member.value),
    ...(plot?.points ?? []).map((point) => point.value),
    ...statistics.flatMap(({ minimum, median, maximum, mean }) => [minimum, median, maximum, mean]),
  ];
  const ranked = members
    .flatMap(({ rank, value }) => (rank === null ? [] : [{ rank, value }]))
    .sort((a, b) => a.rank - b.rank)
    .map(({ value }) => value);
  const order =
    target === null ? undefined : (a: number, b: number) => compareDistance(a, b, target);
  return [
    ...limitComparisons(values, range ?? { lower: target }),
    ...ranked.slice(1).flatMap((value, i) => orderComparisons([ranked[i], value], { order })),
  ];
}
