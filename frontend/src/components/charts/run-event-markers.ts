import { CHART_ANIMATION } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import { numericExtent } from '@/lib/numeric-extent';
import { humanizeCode } from '@/lib/status';
import type { RunDataResponse, RunEventSummary } from '@/lib/validation/runs.schema';
import {
  EVENT_LABEL_SIZE_PX,
  eventLabelOption,
  type PlotInsets,
  placeEventLabels,
} from './event-label-placement';

// Run events as chart annotations: markers on the elapsed-hours axis and the series they ride.

const MS_PER_HOUR = 3_600_000;

export interface RunEventMarker {
  hours: number;
  label: string;
}

export function plottedTimeExtent(data: RunDataResponse): [number, number] | null {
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
  events: readonly RunEventSummary[] | undefined
): RunEventMarker[] {
  if (!events || events.length === 0 || !data.origin_ts_utc) return [];
  const start = Date.parse(data.origin_ts_utc);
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

/** Where the plot sits on the canvas, which the labels above it are placed against. */
export interface EventLabelGeometry {
  xDomain: readonly [number, number];
  plotWidthPx: number;
  insets?: PlotInsets;
}

export interface RunEventMarkLine {
  silent: true;
  symbol: 'none';
  animation: false;
  lineStyle: { color: string; type: 'solid'; width: number; opacity: number };
  label: {
    show: true;
    formatter: string;
    color: string;
    fontFamily: string;
    fontSize: number;
    opacity: number;
  };
  data: Array<{
    xAxis: number;
    name: string;
    label: ReturnType<typeof eventLabelOption> | { show: false };
  }>;
}

// Below full strength: a rule spans the whole plot height, and at the series' own weight
// it reads as data.
const EVENT_RULE_OPACITY = 0.6;

/**
 * The markLine for an event set, or undefined when there is nothing to mark. The rules
 * are drawn in the plot and their labels in the strip above it, so no label covers a curve.
 */
export function runEventMarkLine(
  markers: readonly RunEventMarker[],
  theme: ChartTheme,
  geometry: EventLabelGeometry
): RunEventMarkLine | undefined {
  if (markers.length === 0) return undefined;

  return {
    silent: true,
    symbol: 'none',
    animation: CHART_ANIMATION,
    lineStyle: { color: theme.event, type: 'solid', width: 1, opacity: EVENT_RULE_OPACITY },
    // ECharts gives a markLine label its rule's opacity unless it has its own.
    label: {
      show: true,
      formatter: '{b}',
      color: theme.event,
      fontFamily: theme.sans,
      fontSize: EVENT_LABEL_SIZE_PX,
      opacity: 1,
    },
    data: placeEventLabels(
      markers,
      geometry.xDomain,
      geometry.plotWidthPx,
      theme.sans,
      geometry.insets
    ).map(({ hours, label, slot }) => ({
      xAxis: hours,
      name: label,
      label: slot ? eventLabelOption(slot) : { show: false as const },
    })),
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
  theme: ChartTheme,
  geometry: EventLabelGeometry
): RunEventAnnotationSeries | undefined {
  const markLine = runEventMarkLine(markers, theme, geometry);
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
