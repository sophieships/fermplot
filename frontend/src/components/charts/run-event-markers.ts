import { CHART_ANIMATION } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import type { RunDataResponse, RunEventSummary } from '@/lib/validation/runs.schema';

/**
 * Run events on the run-detail chart (rule 6 of `lib/chart-rules.ts`).
 *
 * An inoculation, a feed start or an induction is what makes a curve's shape
 * mean something, and the run page fetched them into a table while the chart
 * beside it drew none of them.
 */

const MS_PER_HOUR = 3_600_000;

export interface RunEventMarker {
  /** Elapsed hours, the x unit the run chart plots. */
  hours: number;
  /** The event type, which is what the marker is labelled with. */
  label: string;
}

/** The elapsed-time span the chart actually draws, or null when it draws nothing. */
function plottedTimeExtent(data: RunDataResponse): [number, number] | null {
  const times =
    data.unified_time.length > 0 ? data.unified_time : data.variables.flatMap((v) => v.times);
  if (times.length === 0) return null;
  return [Math.min(...times), Math.max(...times)];
}

/**
 * The events that can honestly be drawn on this run's time axis.
 *
 * Events carry an absolute `event_ts_utc` and nothing else, while the chart's x
 * axis is elapsed hours, so the run's own start is the only anchor there is --
 * the same one `app/db/backfill_corpus_timestamps.py` re-anchors events onto. A
 * run without a start timestamp (a CSV of elapsed hours, which is most of them)
 * gets no markers rather than markers at a guessed origin.
 *
 * Events outside the plotted span are dropped for the same reason: a marker at
 * t=-14000 h is not a marker, it is a rescaled chart with the whole run squeezed
 * against one edge. The events tab still lists every one of them.
 */
export function runEventMarkers(
  data: RunDataResponse,
  events: readonly RunEventSummary[] | undefined,
  runStartTsUtc: string | null | undefined
): RunEventMarker[] {
  if (!events || events.length === 0 || !runStartTsUtc) return [];
  const start = Date.parse(runStartTsUtc);
  const extent = plottedTimeExtent(data);
  if (!Number.isFinite(start) || !extent) return [];

  return events
    .flatMap((event) => {
      if (!event.event_ts_utc) return [];
      const at = Date.parse(event.event_ts_utc);
      if (!Number.isFinite(at)) return [];
      const hours = (at - start) / MS_PER_HOUR;
      if (hours < extent[0] || hours > extent[1]) return [];
      return [{ hours, label: event.event_type }];
    })
    .sort((left, right) => left.hours - right.hours);
}

export interface RunEventMarkLine {
  silent: true;
  symbol: 'none';
  animation: false;
  lineStyle: { color: string; type: 'dashed'; width: number };
  label: { show: true; formatter: string; color: string; position: 'insideEndTop'; rotate: number };
  data: Array<{ xAxis: number; name: string }>;
}

/**
 * The markLine an event set becomes, or undefined when there is nothing to mark.
 *
 * `--event` is the reserved orange, and rule 6 is that nothing else on a chart
 * uses it: a dashed vertical in that colour reads as "something was done to the
 * process here" and never as a series. `silent` keeps it out of the tooltip and
 * the emphasis cycle -- it is annotation, not data.
 */
export function runEventMarkLine(
  markers: readonly RunEventMarker[],
  theme: ChartTheme
): RunEventMarkLine | undefined {
  if (markers.length === 0) return undefined;

  return {
    silent: true,
    symbol: 'none',
    animation: CHART_ANIMATION,
    lineStyle: { color: theme.event, type: 'dashed', width: 1.5 },
    label: {
      show: true,
      formatter: '{b}',
      color: theme.event,
      position: 'insideEndTop',
      rotate: 90,
    },
    data: markers.map((marker) => ({ xAxis: marker.hours, name: marker.label })),
  };
}
