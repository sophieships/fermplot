import type {
  CustomSeriesRenderItemAPI,
  CustomSeriesRenderItemParams,
  CustomSeriesRenderItemReturn,
} from 'echarts';
import type { CustomSeriesOption } from 'echarts/charts';
import type { MarkAreaComponentOption } from 'echarts/components';
import type { KindedRunEventSummary, RunDataResponse } from '@/lib/api/endpoints/runs';
import { CHART_ANIMATION } from '@/lib/chart-rules';
import { type ChartTheme, readableOn } from '@/lib/chart-theme';
import { eventSourceLabel } from '@/lib/event-source';
import { numericExtent } from '@/lib/numeric-extent';
import { MS_PER_HOUR } from '@/lib/sample-elapsed-hours';
import { humanizeCode } from '@/lib/status';
import {
  byLabelPriority,
  drawsRule,
  eventLabelDrawing,
  eventLabelWeight,
  isFault,
  isIncident,
  isUnrecognised,
  labelRank,
  layoutEventLabels,
  mergeCoincidentMarkers,
  type PlacedEventLabel,
  type RunEventMarker,
} from './event-label-placement';
import { EVENT_LABEL_SIZE_PX } from './panel-style';

// Run events as chart annotations: markers on the elapsed-hours axis and the series they ride.

function plottedTimeExtent(data: RunDataResponse): [number, number] | null {
  const times =
    data.unified_time.length > 0 ? data.unified_time : data.variables.flatMap((v) => v.times);
  return numericExtent(times);
}

/**
 * Events placed on the elapsed-hours axis. An event
 * outside the plotted span is dropped rather than rescaling the chart to reach it.
 */
export function runEventMarkers(
  data: RunDataResponse,
  events: readonly KindedRunEventSummary[] | undefined
): RunEventMarker[] {
  if (!events || events.length === 0) return [];
  const start = Date.parse(data.origin_ts_utc ?? '');
  const extent = plottedTimeExtent(data);
  if (!extent) return [];

  return events
    .flatMap((event) => {
      const hours =
        event.source?.hours ?? (Date.parse(event.event_ts_utc ?? '') - start) / MS_PER_HOUR;
      if (!Number.isFinite(hours)) return [];
      if (hours < extent[0] || hours > extent[1]) return [];
      return [
        {
          hours,
          label: humanizeCode(event.event_type) || event.event_type,
          kind: event.event_kind,
          ...(event.source && { source: eventSourceLabel(event.source) }),
        },
      ];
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

const EVENT_MARK_HALF_WIDTH_PX = 4.5;
const EVENT_MARK_HEIGHT_PX = 6;

function incidentMark(x: number, plotTopPx: number, theme: ChartTheme) {
  return {
    type: 'polygon' as const,
    shape: {
      // Inside the plot, hanging from its top edge: the pointer is over the plot when it is
      // over the mark, which is where the hover card is drawn.
      points: [
        [x - EVENT_MARK_HALF_WIDTH_PX, plotTopPx],
        [x + EVENT_MARK_HALF_WIDTH_PX, plotTopPx],
        [x, plotTopPx + EVENT_MARK_HEIGHT_PX],
      ],
    },
    // Outlined in the card colour, so two incidents an hour apart stay two marks.
    style: { fill: theme.event, stroke: theme.card, lineWidth: 1 },
  };
}

const EVENT_RING_RADIUS_PX = 3;

function unrecognisedMark(x: number, plotTopPx: number, theme: ChartTheme) {
  return {
    type: 'circle' as const,
    shape: { cx: x, cy: plotTopPx + EVENT_RING_RADIUS_PX + 1, r: EVENT_RING_RADIUS_PX },
    style: { fill: theme.card, stroke: theme.event, lineWidth: 1.5 },
  };
}

interface EventMark {
  hours: number;
  shape: 'incident' | 'unrecognised';
}

function marksOf(markers: readonly RunEventMarker[]): EventMark[] {
  const at = (keep: (marker: RunEventMarker) => boolean) => [
    ...new Set(markers.filter(keep).map((marker) => marker.hours)),
  ];
  return [
    ...at(isIncident).map((hours) => ({ hours, shape: 'incident' as const })),
    ...at(isUnrecognised).map((hours) => ({ hours, shape: 'unrecognised' as const })),
  ];
}

/**
 * Draws the labels at render time against the plot ECharts laid out, so they are placed
 * again on every zoom and resize. ECharts calls this once per item; the first call of a
 * render lays out the whole set and the others reuse it. The items after the labels are
 * marks at the top of the plot.
 */
function renderEventLabels(
  labelled: readonly RunEventMarker[],
  rules: readonly RunEventMarker[],
  marks: readonly EventMark[],
  theme: ChartTheme
) {
  let layout: { key: string; placed: Map<number, PlacedEventLabel> } | null = null;
  return (
    params: CustomSeriesRenderItemParams,
    api: CustomSeriesRenderItemAPI
  ): CustomSeriesRenderItemReturn => {
    // ECharts types coordSys as a broad union; cartesian2d always supplies {x, y, width}.
    // eslint-disable-next-line no-restricted-syntax
    const box = params.coordSys as unknown as { x: number; y: number; width: number };
    const toPx = (hours: number) => api.coord([hours, Number.NaN])[0];
    if (params.dataIndex >= labelled.length) {
      const mark = marks[params.dataIndex - labelled.length];
      const x = toPx(mark.hours);
      if (x < box.x || x > box.x + box.width) return null;
      return mark.shape === 'incident'
        ? incidentMark(x, box.y, theme)
        : unrecognisedMark(x, box.y, theme);
    }
    // The time axis is linear, so the plot span and two points fix every position.
    const key = [box.x, box.width, toPx(0), toPx(1)].join(' ');
    if (layout?.key !== key) {
      const placed = layoutEventLabels(
        labelled.map((marker) => ({
          rulePx: toPx(marker.hours),
          text: marker.label,
          rank: labelRank(marker),
          strong: isFault(marker),
        })),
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
            fill: readableOn(theme.event, theme.card),
            fontFamily: theme.sans,
            fontSize: EVENT_LABEL_SIZE_PX,
            fontWeight: eventLabelWeight(mine.strong),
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
  /** The event the time axis names, from `axisOriginLabel`: it draws nothing at hour 0. */
  axisOrigin: string | null;
  markArea?: MarkAreaComponentOption;
}

export type EventAnnotationSeries = CustomSeriesOption & { id: string; figureLabel: string };

/**
 * The data-less series events are drawn on: rules, bands, marks at the top of the plot and the
 * labels above it. A markLine on `series[0]` disappears when the legend hides that series; this
 * series adds nothing to the y extent.
 */
export function eventAnnotationSeries({
  id,
  markers,
  theme,
  axisOrigin,
  markArea,
}: EventAnnotationInput): EventAnnotationSeries | undefined {
  const shown = markers.filter(
    (marker) => marker.hours !== 0 || marker.label !== axisOrigin || isIncident(marker)
  );
  const timeline = shown.filter(drawsRule);
  const marks = marksOf(shown);
  const markLine = runEventMarkLine(timeline, theme);
  if (!markLine && marks.length === 0 && !markArea) return undefined;
  const rules = mergeCoincidentMarkers(timeline);
  const labelled = byLabelPriority(rules);

  return {
    id,
    name: id,
    figureLabel: 'Event',
    type: 'custom',
    silent: true,
    // Above the curves and points, below the rules: an assay point drawn where an incident
    // mark hangs would otherwise hide the mark.
    z: 4,
    animation: CHART_ANIMATION,
    tooltip: { show: false },
    xAxisIndex: 0,
    yAxisIndex: 0,
    encode: { x: 0 },
    data: [...labelled.map((marker) => [marker.hours]), ...marks.map(({ hours }) => [hours])],
    renderItem: renderEventLabels(labelled, rules, marks, theme),
    ...(markLine ? { markLine } : {}),
    ...(markArea ? { markArea } : {}),
  };
}

export function visibleMarkerPixel(
  hours: number,
  toPx: (hours: number) => number,
  inPlot: (x: number) => boolean
) {
  const x = toPx(hours);
  return inPlot(x) ? x : null;
}

// A rule is one pixel wide; the reach is a steady hand either side of it.
const EVENT_HOVER_REACH_PX = 4;

/**
 * The hour of the event drawn nearest the pointer, or null when none is within reach. An
 * event outside the plot, zoomed out of view, is not drawn and is never found.
 */
export function eventHoursNear(
  markers: readonly RunEventMarker[],
  pointerPx: number,
  toPx: (hours: number) => number,
  inPlot: (px: number) => boolean
): number | null {
  let nearest: { hours: number; distance: number } | null = null;
  for (const { hours } of markers) {
    const px = visibleMarkerPixel(hours, toPx, inPlot);
    if (px === null) continue;
    const distance = Math.abs(px - pointerPx);
    if (distance <= EVENT_HOVER_REACH_PX && (!nearest || distance < nearest.distance)) {
      nearest = { hours, distance };
    }
  }
  return nearest?.hours ?? null;
}

/** The names of the events at an hour, once each. */
export function eventLabelsAt(markers: readonly RunEventMarker[], hours: number): string[] {
  return [
    ...new Set(
      markers
        .filter((marker) => marker.hours === hours)
        .map((m) => (m.source ? `${m.label} · ${m.source}` : m.label))
    ),
  ];
}

/** Never rendered; not a metric label, so a workspace variable name cannot collide with it. */
export const RUN_EVENT_SERIES_ID = '__fermplot_run_events__';
