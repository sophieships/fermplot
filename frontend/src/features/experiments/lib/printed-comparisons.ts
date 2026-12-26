import type {
  EffectsFit,
  EffectsPrediction,
  EffectsScreeningFit,
  ResponseSummary,
} from '@/lib/api/endpoints/study-results';
import { comparisonFormatter, type PrintedComparison } from '@/lib/format-measurement';
import { compareDecimal } from './compare-decimal';

type Value = number | null | undefined;
type Bound = number | string | null | undefined;
type Limit = { lower?: Bound; upper?: Bound };
type Candidate = NonNullable<EffectsFit['candidates']>[number];
type Forecast = {
  prediction: EffectsPrediction['prediction'] | Candidate['prediction'];
  limit?: EffectsPrediction['limit'] | Candidate['limits'][number];
};

type OrderOptions = {
  size?: (value: number) => number;
};
type Interval = { estimate: number; low: Value; high: Value };
type Confirmation = NonNullable<EffectsFit['confirmations']>[number];

const NO_CHANGE = { lower: 1 };

const present = (values: readonly Value[]) => values.filter((value) => value != null);

/** Keep values printed together in the order used to compare them. */
export function orderComparisons(
  values: readonly Value[],
  { size = (value) => value }: OrderOptions = {}
): PrintedComparison[] {
  const ordered = present(values).sort((left, right) => size(left) - size(right));
  const steps = (items: readonly number[]) =>
    ordered.slice(1).map((_, index) => Math.sign(size(items[index + 1]) - size(items[index])));
  const stored = steps(ordered);
  return [
    {
      values: ordered,
      compare: (...printed) => steps(printed).filter((step, i) => step === stored[i]).length,
    },
  ];
}

/**
 * Declared limits print in full, so only `values` can gain figures. A limit can be decimal text
 * with more figures than a number holds.
 */
export function limitComparisons(
  values: readonly Value[],
  limit: Limit | null | undefined
): PrintedComparison[] {
  return [limit?.lower, limit?.upper].flatMap((bound) =>
    bound == null
      ? []
      : present(values).map((value) => ({
          values: [value],
          compare: (printed: number) => compareDecimal(String(printed), String(bound)),
        }))
  );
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
  const values = [estimate, result.low, result.high];
  const { low, high, ratio_low, ratio_high } = target;
  return [
    ...(onMargin(result)
      ? [{ values: [estimate], compare: (printed: number) => Number(printed === estimate) }]
      : []),
    ...orderComparisons(values),
    ...limitComparisons(values, { lower: ratio_low ?? low, upper: ratio_high ?? high }),
    ...(ratio_low == null ? [] : limitComparisons(values, NO_CHANGE)),
  ];
}

/** An effect, its interval, and the sizes that count as detected and as detectable. */
export function effectComparisons(
  { estimate, low, high, resolution_threshold, detectable_effect }: EffectsFit['effects'][number],
  scale: EffectsFit['scale']
): PrintedComparison[] {
  const log = scale === 'log';
  const thresholds = [resolution_threshold, detectable_effect];
  return [
    ...orderComparisons([estimate, low, high]),
    ...orderComparisons([estimate, ...thresholds], {
      size: (value) => (log ? Math.max(value, 1 / value) : Math.abs(value)),
    }),
    ...(log ? limitComparisons([estimate, low, high, ...thresholds], NO_CHANGE) : []),
  ];
}

/** Every screened effect and its magnitude, against both margins of error. */
export function screeningComparisons({
  effects,
  me,
  sme,
  scale,
}: EffectsScreeningFit): PrintedComparison[] {
  const values = effects.flatMap(({ effect, abs_effect }) => [effect, abs_effect]);
  const log = scale === 'log';
  return [
    ...[me, sme].flatMap((margin) =>
      limitComparisons(values, { lower: log ? 1 / margin : -margin, upper: margin })
    ),
    ...(log ? limitComparisons(values, NO_CHANGE) : []),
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
  return limitComparisons(values, { lower: range_low, upper: range_high });
}
