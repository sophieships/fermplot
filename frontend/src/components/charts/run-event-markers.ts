import { CHART_ANIMATION } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import { numericExtent } from '@/lib/numeric-extent';
import { humanizeCode } from '@/lib/status';
import type { RunDataResponse, RunEventSummary } from '@/lib/validation/runs.schema';

// Run events as chart annotations: markers on the elapsed-hours axis and the series they ride.

const MS_PER_HOUR = 3_600_000;

export interface RunEventMarker {
  hours: number;
  label: string;
}

function plottedTimeExtent(data: RunDataResponse): [number, number] | null {
  const times =
    data.unified_time.length > 0 ? data.unified_time : data.variables.flatMap((v) => v.times);
  return numericExtent(times);
}

/**
 * Events placed on the elapsed-hours axis. No run start means no markers; an event
 * outside the plotted span is dropped rather than rescaling the chart to reach it.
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
      return [{ hours, label: humanizeCode(event.event_type) || event.event_type }];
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

/** The markLine for an event set, or undefined when there is nothing to mark. */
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

/** Never rendered; not a metric label, so a workspace variable name cannot collide with it. */
export const RUN_EVENT_SERIES_ID = '__fermplot_run_events__';

/**
 * The data-less series the events are drawn on. A markLine on `series[0]` disappears
 * when the legend hides that series; an empty series adds nothing to either axis extent.
 */
export interface RunEventAnnotationSeries {
  id: string;
  name: string;
  type: 'line';
  data: [];
  silent: true;
  showSymbol: false;
  animation: false;
  legendHoverLink: false;
  tooltip: { show: false };
  xAxisIndex: 0;
  yAxisIndex: 0;
  markLine: RunEventMarkLine;
}

export function runEventAnnotationSeries(
  markers: readonly RunEventMarker[],
  theme: ChartTheme
): RunEventAnnotationSeries | undefined {
  const markLine = runEventMarkLine(markers, theme);
  if (!markLine) return undefined;

  return {
    id: RUN_EVENT_SERIES_ID,
    name: RUN_EVENT_SERIES_ID,
    type: 'line',
    data: [],
    silent: true,
    showSymbol: false,
    animation: CHART_ANIMATION,
    legendHoverLink: false,
    tooltip: { show: false },
    xAxisIndex: 0,
    yAxisIndex: 0,
    markLine,
  };
}
