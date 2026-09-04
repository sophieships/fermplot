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
 */
export const CHART_ANIMATION = false;
export const GAP_SPAN_ALPHA = 0.08;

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
