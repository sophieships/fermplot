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

// The nearest round step on a log scale: rounding up instead can leave the top half of
// the axis empty (a 0–104 extent on four ticks becomes 0–150).
function niceStep(rough: number): number {
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const nearest = NICE_FACTORS.reduce((best, factor) =>
    Math.abs(Math.log(factor * magnitude) - Math.log(rough)) <
    Math.abs(Math.log(best * magnitude) - Math.log(rough))
      ? factor
      : best
  );
  return snap(nearest * magnitude);
}

function nextStep(step: number): number {
  const magnitude = 10 ** Math.floor(Math.log10(step));
  const factor = Math.round(step / magnitude);
  return snap((NICE_FACTORS.find((candidate) => candidate > factor) ?? 10) * magnitude);
}

// The figures every decimal keeps through binary64, and the precision a tick label prints to.
const TICK_FIGURES = 15;

// `0.1 * 3` is `0.30000000000000004`; an axis bound that long prints as a tick label.
function snap(value: number): number {
  return Number(value.toPrecision(TICK_FIGURES));
}

/** The step nearest `(high - low) / ticks`, wide enough that no two ticks share a label. */
function axisStep(low: number, high: number, ticks: number): number {
  const magnitude = Math.max(Math.abs(low), Math.abs(high));
  // One figure in hand: headroom can carry the last tick past the next power of ten.
  const finest = 10 ** (Math.floor(Math.log10(magnitude)) + 2 - TICK_FIGURES);
  return niceStep(Math.max((high - low) / ticks, finest));
}

function paddedExtent([min, max]: readonly [number, number]): [number, number] {
  if (min === max) {
    const pad = Math.abs(min) > 0 ? Math.abs(min) * 0.1 : 1;
    return [min - pad, max + pad];
  }
  return [min, max + (max - min) * NICE_HEADROOM];
}

/** `extent` with headroom, widened to about `ticks` round steps. */
export function niceExtent(
  extent: readonly [number, number] | null,
  ticks = 3
): NiceAxisExtent | null {
  if (!extent || !Number.isFinite(extent[0]) || !Number.isFinite(extent[1])) return null;
  const [low, high] = paddedExtent(extent);
  const interval = axisStep(low, high, ticks);
  return {
    min: snap(Math.floor(low / interval) * interval),
    max: snap(Math.ceil(high / interval) * interval),
    interval,
  };
}

/** `extent` with headroom on exactly `intervals` round steps, so two axes share gridlines. */
export function alignedNiceExtent(
  extent: readonly [number, number] | null,
  intervals: number
): NiceAxisExtent | null {
  if (!extent || !Number.isFinite(extent[0]) || !Number.isFinite(extent[1])) return null;
  const [low, high] = paddedExtent(extent);
  let interval = axisStep(low, high, intervals);
  for (;;) {
    const min = Math.floor(low / interval) * interval;
    if (min + intervals * interval >= high) {
      return { min: snap(min), max: snap(min + intervals * interval), interval };
    }
    interval = nextStep(interval);
  }
}

/** The ticks drawn on a nice extent, both ends included. */
export function axisTicks({ min, max, interval }: NiceAxisExtent): number[] {
  // Counted in whole steps from zero: adding steps to `min` leaves 5.6e-17 where zero belongs.
  const first = Math.round(min / interval);
  const last = Math.round(max / interval);
  return Array.from({ length: last - first + 1 }, (_, index) => snap((first + index) * interval));
}
