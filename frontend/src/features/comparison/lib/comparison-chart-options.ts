import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { MS_PER_HOUR } from '@/lib/sample-elapsed-hours';
import { comparisonPlotSeries } from './compare-assay-series';

/**
 * `absolute` answers with `timestamps` as x, and most runs carry no timestamps, so the chart
 * is empty while the data is fine. The view retries on elapsed hours.
 */

/** Counted, not built: materialising every pair allocated the whole comparison twice for a `=== 0` test. */
export function comparisonPlottedPointCount(comparison: RunComparisonResponse): number {
  const needsTimestamp = comparison.alignment.x_field === 'timestamps';
  let total = 0;
  for (const series of comparisonPlotSeries(comparison)) {
    if (!needsTimestamp) {
      total += series.times.length;
      continue;
    }
    for (const timestamp of series.timestamps) {
      if (timestamp) total += 1;
    }
  }
  return total;
}

/** True when an absolute-time response is empty only because its points have `times` and no `timestamps`. */
export function shouldFallbackToRelativeAlignment(comparison: RunComparisonResponse): boolean {
  return (
    comparison.alignment.mode === 'absolute' &&
    comparison.alignment.x_field === 'timestamps' &&
    comparisonPlottedPointCount(comparison) === 0 &&
    comparisonPlotSeries(comparison).some((series) =>
      series.times.some((hours) => Number.isFinite(hours))
    )
  );
}

/** Clock time stays on while the cohort's clock span is at most this many times its longest run. */
export const CLOCK_SPAN_MAX_RUN_MULTIPLE = 3;

/**
 * Why clock time is unreadable for this response, or null when it is readable: runs that started
 * weeks apart put a few-day run on a months-long axis, where each run is a vertical sliver.
 */
export function clockSpanFallbackNotice(comparison: RunComparisonResponse): string | null {
  if (comparison.alignment.x_field !== 'timestamps') return null;
  const runs = new Map<string, { first: number; last: number }>();
  for (const series of comparisonPlotSeries(comparison)) {
    for (const timestamp of series.timestamps) {
      const at = timestamp ? Date.parse(timestamp) : Number.NaN;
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
  // A run's length is its stored duration; the plotted points cover only the requested metrics.
  const stored = new Map(comparison.runs.map((run) => [run.id, run.duration_hours]));
  let first = Number.POSITIVE_INFINITY;
  let last = Number.NEGATIVE_INFINITY;
  let longestHours = 0;
  for (const [runId, run] of runs) {
    first = Math.min(first, run.first);
    last = Math.max(last, run.last);
    const storedHours = stored.get(runId);
    const lengthHours =
      storedHours != null && storedHours > 0 ? storedHours : (run.last - run.first) / MS_PER_HOUR;
    longestHours = Math.max(longestHours, lengthHours);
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
