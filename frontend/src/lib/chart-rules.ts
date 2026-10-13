/**
 * The chart contract (#565); every option builder spreads these in.
 * 1. `smooth: false`, `animation: false`, `connectNulls: false`: a curve or an animation
 *    shows readings the run never had, and joining across a null fills a gap the data does not.
 * 2. Value axes are `scale: true`: a zero anchor flattens a narrow-band curve (pH 6.8-7.2).
 * 3. Every plotted value goes through `formatMeasurement` (`lib/format-measurement.ts`).
 * 4. Colour by slot order within one chart, stable while shown, never from a global identity.
 * 5. Colours come from `lib/chart-theme.ts` tokens, never hex.
 * 6. Run events are `--event` markLines and nothing else on a chart is that colour.
 * 7. A downsampled response says so above the chart.
 * 8. A logarithmic axis is base 10; nonpositive values are omitted, never clamped, and the
 *    omission is stated beside the chart.
 */
export const CHART_ANIMATION = false;
export const GAP_SPAN_ALPHA = 0.08;
export const EVENT_BAND_ALPHA = 0.06;

export interface ChartGapSpan {
  from: number;
  to: number;
}

export interface GapAwareSeries {
  points: [number, number | null][];
  gapSpans: ChartGapSpan[];
}

/** Insert display-only nulls and spans from server flags aligned with stored points. */
export function gapAwareSeries(
  points: readonly [number, number | null][],
  gapAfter: readonly boolean[]
): GapAwareSeries {
  const chartPoints: [number, number | null][] = [];
  const gapSpans: ChartGapSpan[] = [];
  points.forEach((point, index) => {
    chartPoints.push([point[0], point[1]]);
    const next = points[index + 1];
    if (!gapAfter[index] || next === undefined) return;
    chartPoints.push([next[0], null]);
    gapSpans.push({ from: point[0], to: next[0] });
  });
  return { points: chartPoints, gapSpans };
}

export function baseSeries(): { smooth: false; connectNulls: false } {
  return { smooth: false, connectNulls: false };
}

export function baseValueAxis(): { type: 'value'; scale: true } {
  return { type: 'value', scale: true };
}

export function baseLogAxis(): { type: 'log'; logBase: 10 } {
  return { type: 'log', logBase: 10 };
}

export interface LogSafeSeries {
  points: [number, number | null][];
  omitted: number;
}

function drawableOnLog(value: number | null): boolean {
  return value !== null && Number.isFinite(value) && value > 0;
}

/**
 * A curve's points with every value a log axis cannot place turned into a break.
 * Clamping instead would draw a reading the run never had (rule 8); a value already null
 * is a gap, not an omission, so it is not counted.
 */
export function logSafeSeries(points: readonly [number, number | null][]): LogSafeSeries {
  let omitted = 0;
  const safe: [number, number | null][] = points.map(([hours, value]) => {
    if (value === null || drawableOnLog(value)) return [hours, value];
    omitted += 1;
    return [hours, null];
  });
  return { points: safe, omitted };
}

export interface LogSafeScatter {
  points: [number, number][];
  omitted: number;
}

/** The scatter variant: a point a log axis cannot place is dropped, not moved. */
export function logSafeScatter(points: readonly [number, number][]): LogSafeScatter {
  const safe: [number, number][] = [];
  let omitted = 0;
  for (const [hours, value] of points) {
    if (drawableOnLog(value)) safe.push([hours, value]);
    else omitted += 1;
  }
  return { points: safe, omitted };
}

/** True when a value can sit on a base-10 log axis: finite and strictly positive. */
export function isLogDrawable(value: number | null | undefined): boolean {
  return value != null && drawableOnLog(value);
}
