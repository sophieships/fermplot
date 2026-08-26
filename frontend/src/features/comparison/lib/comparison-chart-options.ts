import type { RunComparisonResponse } from '@/lib/validation/runs.schema';

/**
 * Whether a comparison response can be plotted on the axis it was asked for.
 *
 * `POST /runs/compare` answers `absolute` with `ts_utc` as the x field, and most runs
 * arrive as a CSV of elapsed hours with no absolute timestamps at all — so an absolute
 * request against them comes back full of points that cannot be placed, and the chart is
 * empty while the data is fine. The view retries on elapsed hours and says it did.
 *
 * All that is left of what was once this module's chart-option builders: Compare draws
 * through `MetricPanel` and `compare-overlay-option.ts` now, and both take the cohort
 * shapes `compare-cohort.ts` resolves rather than the raw response.
 */

/**
 * How many of a response's points can actually be placed on the axis it was asked for.
 *
 * Counted rather than built: this only ever feeds a `=== 0` test, and materialising every
 * `[x, value]` pair of a six-run cohort to take its length was allocating the whole
 * comparison twice to answer a yes/no question.
 */
export function comparisonPlottedPointCount(comparison: RunComparisonResponse): number {
  // On the absolute axis a point without a timestamp has nowhere to go; on the elapsed
  // one every point carries its own `time_hours`.
  const needsTimestamp = comparison.alignment.x_field === 'ts_utc';
  let total = 0;
  for (const series of comparison.series) {
    for (const point of series.points) {
      if (!needsTimestamp || point.ts_utc) total += 1;
    }
  }
  return total;
}

/**
 * True when an absolute-time response is empty *only* because it has no timestamps.
 *
 * The distinction matters: a comparison with no numbers at all is a run problem the empty
 * state has to explain, while one whose points all carry `time_hours` and no `ts_utc` is a
 * question asked on the wrong axis, which the view can answer by asking again.
 */
export function shouldFallbackToRelativeAlignment(comparison: RunComparisonResponse): boolean {
  return (
    comparison.alignment.mode === 'absolute' &&
    comparison.alignment.x_field === 'ts_utc' &&
    comparisonPlottedPointCount(comparison) === 0 &&
    comparison.series.some((series) =>
      series.points.some((point) => Number.isFinite(point.time_hours))
    )
  );
}
