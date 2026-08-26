import type { RunComparisonResponse, RunComparisonSeries } from '@/lib/validation/runs.schema';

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

/** The `[x, value]` pairs a series contributes on the response's own x field. */
export function plottedPoints(
  series: RunComparisonSeries,
  xField: RunComparisonResponse['alignment']['x_field']
): Array<[string | number, number]> {
  return series.points
    .map((point) => {
      if (xField === 'ts_utc') {
        return point.ts_utc ? [point.ts_utc, point.value] : null;
      }
      return [point.time_hours, point.value];
    })
    .filter((point): point is [string | number, number] => point !== null);
}

export function comparisonPlottedPointCount(comparison: RunComparisonResponse): number {
  return comparison.series.reduce(
    (total, series) => total + plottedPoints(series, comparison.alignment.x_field).length,
    0
  );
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
