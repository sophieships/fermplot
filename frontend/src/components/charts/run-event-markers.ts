import type {
  CustomSeriesRenderItemAPI,
  CustomSeriesRenderItemParams,
  CustomSeriesRenderItemReturn,
} from 'echarts';
import type { CustomSeriesOption } from 'echarts/charts';
import type { MarkAreaComponentOption } from 'echarts/components';
import type { RunDataResponse, RunEventSummary } from '@/lib/api/endpoints/runs';
import { CHART_ANIMATION } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import { numericExtent } from '@/lib/numeric-extent';
import { MS_PER_HOUR } from '@/lib/sample-elapsed-hours';
import { humanizeCode } from '@/lib/status';
import {
  EVENT_LABEL_SIZE_PX,
  eventLabelDrawing,
  layoutEventLabels,
  mergeCoincidentMarkers,
  type PlacedEventLabel,
  type RunEventMarker,
} from './event-label-placement';

// Run events as chart annotations: markers on the elapsed-hours axis and the series they ride.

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

export interface RunEventMarkLine {
  silent: true;
  symbol: 'none';
  animation: false;
  lineStyle: { color: string; type: 'solid'; width: number; opacity: number };
  label: { show: false };
  emphasis: { disabled: true };
  data: Array<{ xAxis: number; name: string }>;
}

// Below full strength: a rule spans the whole plot height, and at the series' own weight
// it reads as data.
const EVENT_RULE_OPACITY = 0.6;

/** One rule per event time, or undefined when there is nothing to mark. */
export function runEventMarkLine(
  markers: readonly RunEventMarker[],
  theme: ChartTheme
): RunEventMarkLine | undefined {
  if (markers.length === 0) return undefined;

  return {
    silent: true,
    symbol: 'none',
    animation: CHART_ANIMATION,
    lineStyle: { color: theme.event, type: 'solid', width: 1, opacity: EVENT_RULE_OPACITY },
    label: { show: false },
    emphasis: { disabled: true },
    data: mergeCoincidentMarkers(markers).map(({ hours, label }) => ({
      xAxis: hours,
      name: label,
    })),
  };
}

/**
 * Draws the labels at render time against the plot ECharts laid out, so they are placed
 * again on every zoom and resize. ECharts calls this once per label; the first call of a
 * render lays out the whole set and the others reuse it.
 */
function renderEventLabels(
  labelled: readonly RunEventMarker[],
  rules: readonly RunEventMarker[],
  theme: ChartTheme
) {
  let layout: { key: string; placed: Map<number, PlacedEventLabel> } | null = null;
  return (
    params: CustomSeriesRenderItemParams,
    api: CustomSeriesRenderItemAPI
  ): CustomSeriesRenderItemReturn => {
    const box = params.coordSys as unknown as { x: number; y: number; width: number };
    const toPx = (hours: number) => api.coord([hours, Number.NaN])[0];
    // The time axis is linear, so the plot span and two points fix every position.
    const key = [box.x, box.width, toPx(0), toPx(1)].join(' ');
    if (layout?.key !== key) {
      const placed = layoutEventLabels(
        labelled.map((marker) => ({ rulePx: toPx(marker.hours), text: marker.label })),
        rules.map((marker) => toPx(marker.hours)),
        { left: box.x, right: box.x + box.width },
        theme.sans
      );
      layout = { key, placed: new Map(placed.map((label) => [label.index, label])) };
    }
    const mine = layout.placed.get(params.dataIndex);
    if (!mine) return null;
    const { textLeft, textBottom, leader } = eventLabelDrawing(mine, box.y);
    return {
      type: 'group',
      children: [
        {
          type: 'text',
          style: {
            text: mine.text,
            x: textLeft,
            y: textBottom,
            align: 'left',
            verticalAlign: 'bottom',
            fill: theme.event,
            fontFamily: theme.sans,
            fontSize: EVENT_LABEL_SIZE_PX,
          },
        },
        ...(leader
          ? [
              {
                type: 'polyline' as const,
                shape: { points: leader },
                style: {
                  stroke: theme.event,
                  lineWidth: 1,
                  fill: 'none',
                  opacity: EVENT_RULE_OPACITY,
                },
              },
            ]
          : []),
      ],
    };
  };
}

export interface EventAnnotationInput {
  id: string;
  markers: readonly RunEventMarker[];
  theme: ChartTheme;
  /** The event the time axis names, from `axisOriginLabel`: its rule at hour 0 goes unlabelled. */
  axisOrigin: string | null;
  markArea?: MarkAreaComponentOption;
}

export type EventAnnotationSeries = CustomSeriesOption & { id: string };

/**
 * The data-less series events are drawn on: rules, bands and the labels above the plot. A
 * markLine on `series[0]` disappears when the legend hides that series; this series adds
 * nothing to the y extent.
 */
export function eventAnnotationSeries({
  id,
  markers,
  theme,
  axisOrigin,
  markArea,
}: EventAnnotationInput): EventAnnotationSeries | undefined {
  const markLine = runEventMarkLine(markers, theme);
  if (!markLine && !markArea) return undefined;
  const rules = mergeCoincidentMarkers(markers);
  const labelled = mergeCoincidentMarkers(
    markers.filter((marker) => marker.hours !== 0 || marker.label !== axisOrigin)
  );

  return {
    id,
    name: id,
    type: 'custom',
    silent: true,
    animation: CHART_ANIMATION,
    tooltip: { show: false },
    xAxisIndex: 0,
    yAxisIndex: 0,
    encode: { x: 0 },
    data: labelled.map((marker) => [marker.hours]),
    renderItem: renderEventLabels(labelled, rules, theme),
    ...(markLine ? { markLine } : {}),
    ...(markArea ? { markArea } : {}),
  };
}

/** Never rendered; not a metric label, so a workspace variable name cannot collide with it. */
export const RUN_EVENT_SERIES_ID = '__fermplot_run_events__';
