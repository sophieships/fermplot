import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import type {
  DataZoomComponentOption,
  GridComponentOption,
  MarkAreaComponentOption,
  MarkLineComponentOption,
  TooltipComponentOption,
} from 'echarts/components';
import type { ComposeOption } from 'echarts/core';
import { flaggedPointSeries } from '@/components/charts/flagged-markers';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { assaySeries, panelSlotColor, panelXAxisLabel } from '@/components/charts/metric-panel-option';
import {
  baseSeries,
  baseValueAxis,
  CHART_ANIMATION,
  type ChartGapSpan,
  GAP_SPAN_ALPHA,
} from '@/lib/chart-rules';
import { type ChartTheme, withAlpha } from '@/lib/chart-theme';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { formatUnitSymbol } from '@/lib/units';
import { cohortXDomain, type CohortPanel } from './compare-cohort';

export type CompareOverlayOption = ComposeOption<
  | DataZoomComponentOption
  | GridComponentOption
  | LineSeriesOption
  | MarkAreaComponentOption
  | MarkLineComponentOption
  | ScatterSeriesOption
  | TooltipComponentOption
>;

/** One `markArea` entry. ECharts does not export the type, so it is named through the option. */
type MarkAreaDatum = NonNullable<MarkAreaComponentOption['data']>[number];

export const OVERLAY_PLOT_HEIGHT_PX = 250;
const OVERLAY_TOP_PX = 8;
const OVERLAY_X_AXIS_BAND_PX = 18;
const OVERLAY_GUTTER_PX = 44;
const LABEL_SIZE_PX = 12;
const EVENT_BAND_ALPHA = 0.06;

export const OVERLAY_CHART_HEIGHT_PX =
  OVERLAY_TOP_PX + OVERLAY_PLOT_HEIGHT_PX + OVERLAY_X_AXIS_BAND_PX;

export const MAX_OVERLAY_METRICS = 2;

const SECOND_METRIC_DASH: [number, number] = [3, 2.5];
const REUSED_SLOT_DASH: [number, number] = [6, 3];

function plottablePointCount(points: readonly [number, number | null][]): number {
  let count = 0;
  for (const [, value] of points) {
    if (value !== null && Number.isFinite(value)) count += 1;
  }
  return count;
}

export interface CompareOverlayInput {
  panels: readonly CohortPanel[];
  xDomain: [number, number];
  xMode: 'relative' | 'clock';
  clockOriginMs: number | null;
  eventBands: readonly MetricPanelEventBand[];
  theme: ChartTheme;
}

export interface CompareOverlayAxes {
  axes: CohortPanel[][];
  leftBehind: CohortPanel[];
}

/** The first two metrics, on one axis when they share a unit; the rest are named in the footnote. */
export function overlayAxisGroup(panels: readonly CohortPanel[]): CompareOverlayAxes {
  const origin = panels[0]?.coordinateKey;
  const plotted = panels
    .filter((panel) => panel.coordinateKey === origin)
    .slice(0, MAX_OVERLAY_METRICS);
  const leftBehind = panels.filter((panel) => !plotted.includes(panel));
  if (plotted.length === 0) return { axes: [], leftBehind };
  if (
    plotted.length === 2 &&
    plotted[0].series[0]?.descriptor.unit_id === plotted[1].series[0]?.descriptor.unit_id &&
    (formatUnitSymbol(plotted[0].unit) ?? '') === (formatUnitSymbol(plotted[1].unit) ?? '')
  ) {
    return { axes: [plotted], leftBehind };
  }
  return { axes: plotted.map((panel) => [panel]), leftBehind };
}

function overlayEventSeries(
  input: CompareOverlayInput
): (LineSeriesOption & { id: string }) | undefined {
  if (input.eventBands.length === 0) return undefined;
  const areas: MarkAreaDatum[] = input.eventBands
    .filter((band) => band.to > band.from)
    .map((band) => [
      { xAxis: band.from, itemStyle: { color: withAlpha(input.theme.event, EVENT_BAND_ALPHA) } },
      { xAxis: band.to },
    ]);
  return {
    id: '__fermplot_compare_events__',
    name: '__fermplot_compare_events__',
    type: 'line',
    data: [],
    silent: true,
    showSymbol: false,
    animation: CHART_ANIMATION,
    legendHoverLink: false,
    tooltip: { show: false },
    xAxisIndex: 0,
    yAxisIndex: 0,
    markLine: {
      silent: true,
      symbol: 'none',
      animation: CHART_ANIMATION,
      lineStyle: { color: input.theme.event, type: 'solid', width: 1 },
      label: {
        show: true,
        formatter: '{b}',
        color: input.theme.event,
        position: 'insideEndBottom',
        rotate: 90,
      },
      data: input.eventBands.map((band) => ({ xAxis: band.from, name: band.label })),
    },
    ...(areas.length > 0
      ? { markArea: { silent: true, animation: CHART_ANIMATION, data: areas } }
      : {}),
  };
}

/** Gap spans belong to their own run's series so the tint attributes the outage. */
function gapMarkArea(
  gapSpans: readonly ChartGapSpan[],
  color: string
): Pick<LineSeriesOption, 'markArea'> {
  if (gapSpans.length === 0) return {};
  return {
    markArea: {
      silent: true,
      animation: CHART_ANIMATION,
      data: gapSpans.map((gap) => [
        { xAxis: gap.from, itemStyle: { color: withAlpha(color, GAP_SPAN_ALPHA) } },
        { xAxis: gap.to },
      ]),
    },
  };
}

export function buildCompareOverlayOption(input: CompareOverlayInput): CompareOverlayOption {
  const { theme } = input;
  const { axes } = overlayAxisGroup(input.panels);
  const labelStyle = {
    color: theme.axis,
    fontFamily: theme.mono,
    fontSize: LABEL_SIZE_PX,
  } as const;

  // Position among the plotted metrics, not on an axis: the dash means the metric.
  const metricOrder = new Map(axes.flat().map((panel, index) => [panel.code, index]));

  const series: LineSeriesOption[] = axes.flatMap((group, axisIndex) =>
    group.filter((panel) => !panel.offline).flatMap((panel) =>
      panel.series.map((entry): LineSeriesOption => {
        const color = panelSlotColor(entry.slot, theme);
        // A run past the eighth slot keeps its own longer dash even on the first metric: a repeated colour is otherwise indistinguishable.
        const dash = entry.dashed
          ? REUSED_SLOT_DASH
          : (metricOrder.get(panel.code) ?? 0) > 0
            ? SECOND_METRIC_DASH
            : null;
        return {
          ...baseSeries(),
          name: `${entry.seriesName} — ${panel.name}`,
          type: 'line',
          yAxisIndex: axisIndex,
          data: entry.points.map(([hours, value]) => [hours, value]),
          // A line needs two points. With symbols off, a run with one reading drew nothing at all
          // and was missing from the chart while present in the strip and the table.
          showSymbol: plottablePointCount(entry.points) === 1,
          symbol: 'circle',
          symbolSize: 6,
          lineStyle: dash ? { width: 1.5, type: dash } : { width: 1.5 },
          itemStyle: { color },
          emphasis: {
            scale: false,
            itemStyle: { color, borderColor: theme.card, borderWidth: 1.5 },
          },
          ...gapMarkArea(entry.gapSpans, color),
        };
      })
    )
  );

  // The overlay cannot mark quality on the curve itself, so without these it draws a
  // default read's `suspect` points as ordinary data (`docs/contracts/run-data.md`).
  const markers: ScatterSeriesOption[] = axes.flatMap((group, axisIndex) =>
    group.flatMap((panel) =>
      panel.series.flatMap((entry) => {
        const name = `${entry.seriesName} — ${panel.name}`;
        const points = panel.offline
          ? assaySeries({ ...entry, name }, theme)
          : flaggedPointSeries(name, entry.flaggedPoints, panelSlotColor(entry.slot, theme));
        return points.map((series) => ({ ...series, yAxisIndex: axisIndex }));
      })
    )
  );

  const plotted = axes.flat();
  const xDomain = cohortXDomain(plotted) ?? input.xDomain;
  const events = plotted.every((panel) => panel.canUseRunAnnotations)
    ? overlayEventSeries(input)
    : undefined;

  return {
    animation: CHART_ANIMATION,
    grid: {
      left: OVERLAY_GUTTER_PX,
      right: axes.length > 1 ? OVERLAY_GUTTER_PX : 8,
      top: OVERLAY_TOP_PX,
      bottom: OVERLAY_X_AXIS_BAND_PX,
      containLabel: false,
    },
    tooltip: { trigger: 'axis', showContent: false },
    dataZoom: [
      {
        type: 'inside',
        xAxisIndex: 0,
        zoomOnMouseWheel: 'shift',
        moveOnMouseWheel: false,
        moveOnMouseMove: true,
        filterMode: 'filter',
      },
    ],
    xAxis: {
      type: 'value',
      min: xDomain[0],
      max: xDomain[1],
      scale: false,
      splitNumber: 6,
      splitLine: { show: false },
      axisTick: { show: false },
      axisLine: { lineStyle: { color: theme.border } },
      axisLabel: {
        ...labelStyle,
        hideOverlap: true,
        showMaxLabel: false,
        formatter: (value: number) => panelXAxisLabel(value, input.xMode, input.clockOriginMs),
      },
      axisPointer: {
        show: true,
        type: 'line',
        snap: true,
        lineStyle: { color: theme.primary, width: 1, type: 'solid' },
        label: {
          show: true,
          backgroundColor: theme.primary,
          color: theme.primaryForeground,
          fontFamily: theme.mono,
          fontSize: LABEL_SIZE_PX,
          padding: [2, 4],
          formatter: ({ value }: { value: string | number | Date }) =>
            `${panelXAxisLabel(Number(value), input.xMode, input.clockOriginMs)}${
              input.xMode === 'relative' ? ' h' : ''
            }`,
        },
      },
    },
    yAxis: axes.map((group) => ({
      ...baseValueAxis(),
      splitNumber: 4,
      splitLine: { lineStyle: { color: theme.grid } },
      axisTick: { show: false },
      axisLine: { show: false },
      axisLabel: {
        ...labelStyle,
        showMinLabel: false,
        formatter: (value: number) => formatMeasurementValue(value),
        width: OVERLAY_GUTTER_PX - 8,
        overflow: 'truncate',
      },
      axisPointer: { show: false },
      min: group.reduce<number | undefined>(
        (min, panel) => (panel.yDomain ? Math.min(min ?? panel.yDomain[0], panel.yDomain[0]) : min),
        undefined
      ),
      max: group.reduce<number | undefined>(
        (max, panel) => (panel.yDomain ? Math.max(max ?? panel.yDomain[1], panel.yDomain[1]) : max),
        undefined
      ),
    })),
    series: [...series, ...markers, ...(events ? [events] : [])],
  };
}
