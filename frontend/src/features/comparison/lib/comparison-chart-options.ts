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

/** Clock time stays on while the cohort's clock span is at most this many times its longest run. */
export const CLOCK_SPAN_MAX_RUN_MULTIPLE = 3;

const MS_PER_HOUR = 3_600_000;

/**
 * Why clock time is unreadable for this response, or null when it is readable: runs that started
 * weeks apart put a few-day run on a months-long axis, where each run is a vertical sliver.
 */
export function clockSpanFallbackNotice(comparison: RunComparisonResponse): string | null {
  if (comparison.alignment.x_field !== 'ts_utc') return null;
  const runs = new Map<string, { first: number; last: number }>();
  for (const series of comparison.series) {
    for (const point of series.points) {
      const at = point.ts_utc ? Date.parse(point.ts_utc) : Number.NaN;
      if (!Number.isFinite(at)) continue;
      const run = runs.get(series.run_id);
      if (!run) runs.set(series.run_id, { first: at, last: at });
      else {
        run.first = Math.min(run.first, at);
        run.last = Math.max(run.last, at);
      }
    }
  }
  if (runs.size < 2) return null;
  // A run's length is its recorded start to end; the plotted points cover only the requested metrics.
  const recorded = new Map(
    comparison.runs.map((run) => [
      run.id,
      Date.parse(run.run_end_ts_utc ?? '') - Date.parse(run.run_start_ts_utc ?? ''),
    ])
  );
  let first = Number.POSITIVE_INFINITY;
  let last = Number.NEGATIVE_INFINITY;
  let longestHours = 0;
  for (const [runId, run] of runs) {
    first = Math.min(first, run.first);
    last = Math.max(last, run.last);
    const recordedMs = recorded.get(runId);
    const lengthMs = recordedMs !== undefined && recordedMs > 0 ? recordedMs : run.last - run.first;
    longestHours = Math.max(longestHours, lengthMs / MS_PER_HOUR);
  }
  const spanHours = (last - first) / MS_PER_HOUR;
  if (spanHours <= CLOCK_SPAN_MAX_RUN_MULTIPLE * longestHours) return null;
  return (
    `Clock time would spread these runs over ${durationWords(spanHours)}, more than ` +
    `${CLOCK_SPAN_MAX_RUN_MULTIPLE} times the longest run (${durationWords(longestHours)}), ` +
    'so this view shows elapsed hours from inoculation.'
  );
}

function durationWords(hours: number): string {
  if (hours < 72) return `${Math.round(hours)} h`;
  return `${Math.round(hours / 24)} days`;
}
