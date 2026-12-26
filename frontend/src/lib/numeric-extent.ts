/**
 * `[min, max]` in one pass, or null for an empty list. Not `Math.min(...values)`: the spread
 * passes every element as an argument and V8 throws `RangeError` around 125k, which a run's
 * `unified_time` clears.
 */
export function numericExtent(values: readonly number[]): [number, number] | null {
  if (values.length === 0) return null;
  let min = values[0];
  let max = values[0];
  for (let index = 1; index < values.length; index += 1) {
    const value = values[index];
    if (value < min) min = value;
    else if (value > max) max = value;
  }
  return [min, max];
}

/** A value-axis range on whole steps of 1, 2 or 5 × 10ⁿ, and that step. */
export interface NiceAxisExtent {
  min: number;
  max: number;
  interval: number;
}

// Above the data maximum only: a curve at its maximum otherwise runs along the plot border,
// and padding the minimum would push a zero baseline below zero.
const NICE_HEADROOM = 0.05;

const NICE_FACTORS = [1, 2, 5, 10];

// Read from decimal text: `10 ** -324` is 0, and a step of 0 never widens an axis.
function decadeSteps(value: number): number[] {
  const exponent = value.toExponential().split('e')[1];
  return NICE_FACTORS.map((factor) => Number(`${factor}e${exponent}`));
}

// The nearest round step on a log scale: rounding up instead can leave the top half of
// the axis empty (a 0–104 extent on four ticks becomes 0–150).
function niceStep(rough: number): number {
  const distance = (step: number) => Math.abs(Math.log(step) - Math.log(rough));
  return decadeSteps(rough).reduce((best, step) => (distance(step) < distance(best) ? step : best));
}

function nextStep(step: number): number {
  return decadeSteps(step).find((candidate) => candidate > step) ?? Number.POSITIVE_INFINITY;
}

// The figures every decimal keeps through binary64, and the precision a tick label prints to.
const TICK_FIGURES = 15;

// `0.1 * 3` is `0.30000000000000004`; an axis bound that long prints as a tick label.
function snap(value: number): number {
  const short = Number(value.toPrecision(TICK_FIGURES));
  // Rounding the largest finite values can produce infinity.
  return Number.isFinite(short) ? short : value;
}

/** The step nearest `(high - low) / ticks`, wide enough that no two ticks share a label. */
function axisStep(low: number, high: number, ticks: number): number {
  const magnitude = Math.max(Math.abs(low), Math.abs(high));
  // One figure in hand: headroom can carry the last tick past the next power of ten.
  const finest = 10 ** (Math.floor(Math.log10(magnitude)) + 2 - TICK_FIGURES);
  // Halved first: the difference of two finite ends can pass the largest number.
  const rough = ((high / 2 - low / 2) / ticks) * 2;
  return niceStep(Math.max(rough, finest, Number.MIN_VALUE));
}

function paddedExtent([min, max]: readonly [number, number]): [number, number] {
  const finite = (value: number) => Math.min(Number.MAX_VALUE, Math.max(-Number.MAX_VALUE, value));
  if (min === max) {
    const pad = min === 0 ? 1 : Math.max(Math.abs(min) * 0.1, Number.MIN_VALUE);
    return [finite(min - pad), finite(max + pad)];
  }
  return [min, finite(max + (max / 2 - min / 2) * (2 * NICE_HEADROOM))];
}

// Counted in whole steps from zero: adding steps to `min` leaves 5.6e-17 where zero belongs.
function roundExtent(first: number, last: number, interval: number): NiceAxisExtent | null {
  const min = snap(first * interval);
  const max = snap(last * interval);
  // The span too: ECharts divides by it to place every point.
  return Number.isFinite(max - min) ? { min, max, interval } : null;
}

/** Equal steps over the data itself, for ends that no round step reaches with a finite number. */
function evenExtent(low: number, high: number, intervals: number): NiceAxisExtent | null {
  const interval = high / intervals - low / intervals;
  return Number.isFinite(interval) ? { min: low, max: high, interval } : null;
}

/**
 * `extent` with headroom, widened to about `ticks` round steps and to at least two: an axis
 * aligned to this one can span zero, and no single round step holds both signs.
 */
export function niceExtent(
  extent: readonly [number, number] | null,
  ticks = 3
): NiceAxisExtent | null {
  if (!extent || !Number.isFinite(extent[0]) || !Number.isFinite(extent[1])) return null;
  const [low, high] = paddedExtent(extent);
  const interval = axisStep(low, high, ticks);
  const first = Math.floor(low / interval);
  const last = Math.max(Math.ceil(high / interval), first + 2);
  return roundExtent(first, last, interval) ?? evenExtent(low, high, ticks);
}

/** `extent` with headroom on exactly `intervals` steps, so two axes share gridlines. */
export function alignedNiceExtent(
  extent: readonly [number, number] | null,
  intervals: number
): NiceAxisExtent | null {
  if (!extent || !Number.isFinite(extent[0]) || !Number.isFinite(extent[1])) return null;
  const [low, high] = paddedExtent(extent);
  let interval = axisStep(low, high, intervals);
  while (Number.isFinite(intervals * interval)) {
    const first = Math.floor(low / interval);
    const fits = first * interval + intervals * interval >= high;
    const aligned = fits ? roundExtent(first, first + intervals, interval) : null;
    if (aligned) return aligned;
    interval = nextStep(interval);
  }
  return evenExtent(low, high, intervals);
}

/** The ticks drawn on a nice extent, both ends included. */
export function axisTicks({ min, max, interval }: NiceAxisExtent): number[] {
  const steps = Math.round(max / interval - min / interval);
  const first = Math.round(min / interval);
  const roundTick = (index: number) => snap((first + index) * interval);
  const round = roundTick(0) === min && roundTick(steps) === max;
  return Array.from({ length: steps + 1 }, (_, index) =>
    round ? roundTick(index) : min * (1 - index / steps) + max * (index / steps)
  );
}
