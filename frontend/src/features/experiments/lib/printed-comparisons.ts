import type {
  EffectsFit,
  EffectsPrediction,
  ResponseSummary,
} from '@/lib/api/endpoints/study-results';
import { intervalComparisons, type PrintedComparison } from '@/lib/format-measurement';
import { compareDecimal } from './response-drafts';

type Bound = number | string | null | undefined;
type Limit = { lower?: Bound; upper?: Bound };
type Candidate = NonNullable<EffectsFit['candidates']>[number];
type Forecast = {
  prediction: EffectsPrediction['prediction'] | Candidate['prediction'];
  limit?: EffectsPrediction['limit'] | Candidate['limits'][number];
};

const NO_CHANGE = { lower: 1 };

/**
 * Declared limits print in full, so only `values` can gain figures. A limit can be decimal text
 * with more figures than a number holds.
 */
export function limitComparisons(
  values: readonly number[],
  limit: Limit | null | undefined
): PrintedComparison[] {
  return [limit?.lower, limit?.upper].flatMap((bound) =>
    bound == null
      ? []
      : values.map((value) => ({
          values: [value],
          compare: (printed: number) => compareDecimal(String(printed), String(bound)),
        }))
  );
}

/** A prediction against every interval and limit that can stand beside it, and an observed value. */
export function predictionComparisons(
  { prediction, limit }: Forecast,
  observed: number | null = null
): PrintedComparison[] {
  if (!prediction) return limitComparisons(limit?.bounds ?? [], limit);
  const { estimate, confidence, prediction: interval, one_sided } = prediction;
  const intervals = [confidence, interval, one_sided, limit?.bounds].filter((ends) => ends != null);
  const values = [estimate, observed, ...intervals.flat()].filter((value) => value !== null);
  return [
    ...intervals.flatMap((ends) => intervalComparisons(estimate, ends)),
    ...intervalComparisons(observed, interval),
    ...limitComparisons(values, limit),
  ];
}

/** Zero residual error gives an interval of no width, and p = 0.5 only for contact with a margin. */
export function onMargin({
  low,
  high,
  p_value,
}: NonNullable<EffectsFit['equivalence'][number]['result']>): boolean {
  return low === high && p_value === 0.5;
}

export function equivalenceComparisons({
  target,
  result,
}: EffectsFit['equivalence'][number]): PrintedComparison[] {
  if (!result) return [];
  const { estimate } = result;
  const interval: [number, number] = [result.low, result.high];
  const { low, high, ratio_low, ratio_high } = target;
  return [
    ...(onMargin(result)
      ? [{ values: [estimate], compare: (printed: number) => Number(printed === estimate) }]
      : []),
    ...intervalComparisons(estimate, interval),
    ...limitComparisons(interval, { lower: ratio_low ?? low, upper: ratio_high ?? high }),
    ...(ratio_low == null ? [] : limitComparisons(interval, NO_CHANGE)),
  ];
}

export function effectComparisons(
  effect: EffectsFit['effects'][number],
  scale: EffectsFit['scale']
): PrintedComparison[] {
  const { estimate, low, high, resolution_threshold: threshold } = effect;
  const size = (value: number) => (scale === 'log' ? Math.max(value, 1 / value) : Math.abs(value));
  return [
    ...intervalComparisons(estimate, [low, high]),
    ...(scale === 'log' ? limitComparisons([low, high], NO_CHANGE) : []),
    ...(threshold === null
      ? []
      : [
          {
            values: [estimate, threshold],
            compare: (printed: number, printedThreshold: number) =>
              Math.sign(size(printed) - printedThreshold),
          },
        ]),
  ];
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
  return limitComparisons(
    values.filter((value) => value !== null),
    { lower: range_low, upper: range_high }
  );
}
