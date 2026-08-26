import type { LineSeriesOption } from 'echarts/charts';
import type {
  DataZoomComponentOption,
  GridComponentOption,
  MarkAreaComponentOption,
  MarkLineComponentOption,
  TooltipComponentOption,
} from 'echarts/components';
import type { ComposeOption } from 'echarts/core';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { panelSlotColor, panelXAxisLabel } from '@/components/charts/metric-panel-option';
import { baseSeries, baseValueAxis, CHART_ANIMATION } from '@/lib/chart-rules';
import { type ChartTheme, withAlpha } from '@/lib/chart-theme';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { formatUnitSymbol } from '@/lib/units';
import type { CohortPanel } from './compare-cohort';

/**
 * Overlay: one chart, one axis group, two y-axes at most (#569).
 *
 * The exception mode, for the one reading a grid cannot give — "did this rise while that
 * fell". Its value collapses the moment a third scale is stacked into the gutter, which is
 * exactly what the chart this replaced did with four.
 *
 * Not `RunTimeSeriesChart`, which the run page's Overlay uses: that builder colours a
 * series by its *variable*, and on Compare colour means the run. Six runs of one metric
 * would come out six colours of one thing. Here colour stays the run and **line style
 * separates the metric** — solid for the left axis, dashed 3 2.5 for the right — which is
 * the only channel left once colour is spoken for.
 */

export type CompareOverlayOption = ComposeOption<
  | DataZoomComponentOption
  | GridComponentOption
  | LineSeriesOption
  | MarkAreaComponentOption
  | MarkLineComponentOption
  | TooltipComponentOption
>;

/** One `markArea` entry. ECharts does not export the type, so it is named through the option. */
type MarkAreaDatum = NonNullable<MarkAreaComponentOption['data']>[number];

/** Plot height, in px. The design gives Overlay 250 against a panel's 150. */
export const OVERLAY_PLOT_HEIGHT_PX = 250;
const OVERLAY_TOP_PX = 8;
const OVERLAY_X_AXIS_BAND_PX = 18;
/** Both sides, because Overlay may carry a second axis. */
const OVERLAY_GUTTER_PX = 44;
const LABEL_SIZE_PX = 12;
const EVENT_BAND_ALPHA = 0.06;

export const OVERLAY_CHART_HEIGHT_PX =
  OVERLAY_TOP_PX + OVERLAY_PLOT_HEIGHT_PX + OVERLAY_X_AXIS_BAND_PX;

/** The dash that separates the second metric from the first. Never a second colour. */
const SECOND_METRIC_DASH: [number, number] = [3, 2.5];
/** Runs 7–12 reuse the eight colours; theirs is the longer dash the chips state. */
const REUSED_SLOT_DASH: [number, number] = [6, 3];

export interface CompareOverlayInput {
  /** Every plotted panel, in chip order. The first two units become the axis group. */
  panels: readonly CohortPanel[];
  xDomain: [number, number];
  xMode: 'relative' | 'clock';
  runStartMs: number | null;
  eventBands: readonly MetricPanelEventBand[];
  theme: ChartTheme;
}

export interface CompareOverlayAxes {
  /** The panels on the left axis and, where there is one, the right. */
  axes: CohortPanel[][];
  /** Everything the one axis group could not take, which the footnote has to name. */
  leftBehind: CohortPanel[];
}

/**
 * Overlay's axis group: at most two units, at most two axes.
 *
 * Grouped by unit rather than one axis per metric, so two metrics measured the same way
 * share a scale and can be read against each other — which is the whole point of the mode.
 */
export function overlayAxisGroup(panels: readonly CohortPanel[]): CompareOverlayAxes {
  const byUnit = new Map<string, CohortPanel[]>();
  for (const panel of panels) {
    const key = formatUnitSymbol(panel.unit) ?? '';
    byUnit.set(key, [...(byUnit.get(key) ?? []), panel]);
  }
  const units = [...byUnit.keys()].slice(0, 2);
  const axes = units.map((unit) => byUnit.get(unit) ?? []);
  const taken = new Set(axes.flat());
  return { axes, leftBehind: panels.filter((panel) => !taken.has(panel)) };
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

/** The option for the whole cohort on one axis group. */
export function buildCompareOverlayOption(input: CompareOverlayInput): CompareOverlayOption {
  const { theme } = input;
  const { axes } = overlayAxisGroup(input.panels);
  const labelStyle = {
    color: theme.axis,
    fontFamily: theme.mono,
    fontSize: LABEL_SIZE_PX,
  } as const;

  const series: LineSeriesOption[] = axes.flatMap((group, axisIndex) =>
    group.flatMap((panel, metricIndexOnAxis) =>
      panel.series.map((entry): LineSeriesOption => {
        const color = panelSlotColor(entry.slot, theme);
        // Two dashes have to coexist: the metric's, and the one a reused colour slot
        // wears. A run past the eighth slot on the second metric keeps its own longer
        // dash — it is the more important distinction, because a repeated colour is
        // otherwise indistinguishable while a second metric is named in the header.
        const dash = entry.dashed
          ? REUSED_SLOT_DASH
          : metricIndexOnAxis > 0 || axisIndex > 0
            ? SECOND_METRIC_DASH
            : null;
        return {
          ...baseSeries(),
          name: `${entry.runName} — ${panel.name}`,
          type: 'line',
          yAxisIndex: axisIndex,
          data: entry.points.map(([hours, value]) => [hours, value]),
          showSymbol: false,
          symbol: 'circle',
          symbolSize: 6,
          lineStyle: dash ? { width: 1.5, type: dash } : { width: 1.5 },
          itemStyle: { color },
          emphasis: {
            scale: false,
            itemStyle: { color, borderColor: theme.card, borderWidth: 1.5 },
          },
        };
      })
    )
  );

  const events = overlayEventSeries(input);

  return {
    animation: CHART_ANIMATION,
    grid: {
      left: OVERLAY_GUTTER_PX,
      right: axes.length > 1 ? OVERLAY_GUTTER_PX : 8,
      top: OVERLAY_TOP_PX,
      bottom: OVERLAY_X_AXIS_BAND_PX,
      containLabel: false,
    },
    // One reading for one cursor, as on the grid: the card is rendered in React.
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
      min: input.xDomain[0],
      max: input.xDomain[1],
      scale: false,
      splitNumber: 6,
      splitLine: { show: false },
      axisTick: { show: false },
      axisLine: { lineStyle: { color: theme.border } },
      axisLabel: {
        ...labelStyle,
        hideOverlap: true,
        showMaxLabel: false,
        formatter: (value: number) => panelXAxisLabel(value, input.xMode, input.runStartMs),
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
            `${panelXAxisLabel(Number(value), input.xMode, input.runStartMs)}${
              input.xMode === 'relative' ? ' h' : ''
            }`,
        },
      },
    },
    // An axis is never coloured here, because colour is the run: a green right-hand axis
    // would read as "the green run's axis".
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
      // The union across every panel sharing this axis, so both metrics fit on it.
      min: group.reduce<number | undefined>(
        (min, panel) => (panel.yDomain ? Math.min(min ?? panel.yDomain[0], panel.yDomain[0]) : min),
        undefined
      ),
      max: group.reduce<number | undefined>(
        (max, panel) => (panel.yDomain ? Math.max(max ?? panel.yDomain[1], panel.yDomain[1]) : max),
        undefined
      ),
    })),
    series: [...series, ...(events ? [events] : [])],
  };
}
