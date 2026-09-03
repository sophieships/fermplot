import type { RunComparisonResponse } from '@/lib/validation/runs.schema';

/**
 * `absolute` answers with `ts_utc` as x, and most runs carry no timestamps, so the chart
 * is empty while the data is fine. The view retries on elapsed hours.
 */

/** Counted, not built: materialising every pair allocated the whole comparison twice for a `=== 0` test. */
export function comparisonPlottedPointCount(comparison: RunComparisonResponse): number {
  const needsTimestamp = comparison.alignment.x_field === 'ts_utc';
  let total = 0;
  for (const series of comparison.series) {
    for (const point of series.points) {
      if (!needsTimestamp || point.ts_utc) total += 1;
    }
  }
  return total;
}

/** True when an absolute-time response is empty only because its points have `time_hours` and no `ts_utc`. */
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
