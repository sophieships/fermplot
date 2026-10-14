import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import type {
  DataZoomComponentOption,
  GridComponentOption,
  MarkAreaComponentOption,
  MarkLineComponentOption,
  TooltipComponentOption,
} from 'echarts/components';
import type { ComposeOption } from 'echarts/core';
import { EVENT_LABEL_STRIP_PX } from '@/components/charts/event-label-placement';
import { flaggedPointSeries } from '@/components/charts/flagged-markers';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import {
  assaySeries,
  AXIS_NAME_SIZE_PX,
  dimSeries,
  panelSlotColor,
  panelXAxisLabel,
  panelXAxisName,
  seriesLineWidth,
} from '@/components/charts/metric-panel-option';
import { runEventMarkLine } from '@/components/charts/run-event-markers';
import {
  baseSeries,
  baseValueAxis,
  CHART_ANIMATION,
  type ChartGapSpan,
  EVENT_BAND_ALPHA,
  GAP_SPAN_ALPHA,
} from '@/lib/chart-rules';
import { type ChartTheme, withAlpha } from '@/lib/chart-theme';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { alignedNiceExtent, type NiceAxisExtent, niceExtent, numericExtent } from '@/lib/numeric-extent';
import { formatUnitSymbol } from '@/lib/units';
import { cohortPanelXAxisName } from './compare-alignment';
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
const OVERLAY_TOP_PX = EVENT_LABEL_STRIP_PX + 2;
const OVERLAY_X_AXIS_BAND_PX = 36;
const OVERLAY_GUTTER_PX = 44;
const OVERLAY_RIGHT_PX = 8;
const LABEL_SIZE_PX = 12;
const AXIS_LABEL_MARGIN_PX = 8;
const OVERLAY_Y_TICKS = 4;

export const OVERLAY_CHART_HEIGHT_PX =
  OVERLAY_TOP_PX + OVERLAY_PLOT_HEIGHT_PX + OVERLAY_X_AXIS_BAND_PX;

export const MAX_OVERLAY_METRICS = 2;

/** The second plotted metric's line; the legend draws the same pattern. */
export const SECOND_METRIC_DASH: [number, number] = [3, 2.5];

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
  /** Measured canvas width, which the event labels are placed against. */
  plotWidthPx: number;
  /** Every other run is faded behind this one. */
  highlightRunId?: string | null;
}

export interface CompareOverlayAxes {
  axes: CohortPanel[][];
  leftBehind: CohortPanel[];
}

/** The dash pattern of a plotted metric: the first is solid, the second dashed. */
export function overlayMetricDash(metricIndex: number): [number, number] | null {
  return metricIndex > 0 ? SECOND_METRIC_DASH : null;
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
  input: CompareOverlayInput,
  xDomain: readonly [number, number],
  rightPx: number
): (LineSeriesOption & { id: string }) | undefined {
  const markLine = runEventMarkLine(
    input.eventBands.map((band) => ({ hours: band.from, label: band.label })),
    input.theme,
    {
      xDomain,
      plotWidthPx: input.plotWidthPx,
      insets: { left: OVERLAY_GUTTER_PX, right: rightPx },
    }
  );
  if (!markLine) return undefined;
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
    markLine,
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

/**
 * Each axis covers its panels' union with headroom, on round steps; the second axis takes
 * as many steps as the first, so its ticks fall on the first axis's gridlines.
 */
function alignedAxisExtents(axes: readonly CohortPanel[][]): (NiceAxisExtent | null)[] {
  const unions = axes.map((group) =>
    numericExtent(group.flatMap((panel) => (panel.yDomain ? [...panel.yDomain] : [])))
  );
  const first = niceExtent(unions[0] ?? null, OVERLAY_Y_TICKS);
  return unions.map((union, index) => {
    if (index === 0) return first;
    return first
      ? alignedNiceExtent(union, Math.round((first.max - first.min) / first.interval))
      : niceExtent(union, OVERLAY_Y_TICKS);
  });
}

export function buildCompareOverlayOption(input: CompareOverlayInput): CompareOverlayOption {
  const { theme } = input;
  const { axes } = overlayAxisGroup(input.panels);
  const labelStyle = {
    color: theme.axis,
    fontFamily: theme.mono,
    fontSize: LABEL_SIZE_PX,
  } as const;

  // Position among the plotted metrics, not on an axis: the dash means the metric, and only the metric.
  const metricOrder = new Map(axes.flat().map((panel, index) => [panel.code, index]));
  // Without `highlightRunId` the series are left as built; `null` restores every run to full opacity.
  const dimmed = (runId: string) =>
    input.highlightRunId === undefined
      ? undefined
      : input.highlightRunId !== null && runId !== input.highlightRunId;

  const series: LineSeriesOption[] = axes.flatMap((group, axisIndex) =>
    group.filter((panel) => !panel.offline).flatMap((panel) =>
      panel.series.map((entry): LineSeriesOption => {
        const color = panelSlotColor(entry.slot, theme);
        const dash = overlayMetricDash(metricOrder.get(panel.code) ?? 0);
        const width = seriesLineWidth(entry.reusesColor);
        return dimSeries<LineSeriesOption>({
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
          lineStyle: dash ? { width, type: dash } : { width },
          itemStyle: { color },
          emphasis: {
            scale: false,
            itemStyle: { color, borderColor: theme.card, borderWidth: 1.5 },
          },
          ...gapMarkArea(entry.gapSpans, color),
        }, dimmed(entry.runId));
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
        return points.map((series) =>
          dimSeries({ ...series, yAxisIndex: axisIndex }, dimmed(entry.runId))
        );
      })
    )
  );

  const plotted = axes.flat();
  const xDomain = cohortXDomain(plotted) ?? input.xDomain;
  const rightPx = axes.length > 1 ? OVERLAY_GUTTER_PX : OVERLAY_RIGHT_PX;
  const events = plotted.some((panel) => panel.canUseRunAnnotations)
    ? overlayEventSeries(input, xDomain, rightPx)
    : undefined;
  const yExtents = alignedAxisExtents(axes);

  return {
    animation: CHART_ANIMATION,
    grid: {
      left: OVERLAY_GUTTER_PX,
      right: rightPx,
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
      name: panelXAxisName(input.xMode, input.clockOriginMs, cohortPanelXAxisName(plotted[0])),
      nameLocation: 'middle',
      nameGap: 22,
      nameTextStyle: { color: theme.axis, fontSize: AXIS_NAME_SIZE_PX },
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
    yAxis: axes.map((group, index) => {
      const extent = yExtents[index];
      const right = index > 0;
      return {
        ...baseValueAxis(),
        ...(extent ? { min: extent.min, max: extent.max, interval: extent.interval } : {}),
        splitNumber: OVERLAY_Y_TICKS,
        // One set of gridlines: the second axis is fitted to the first one's ticks.
        splitLine: { show: !right, lineStyle: { color: theme.grid } },
        axisTick: { show: false },
        axisLine: { show: false },
        name: formatUnitSymbol(group[0].unit) ?? undefined,
        nameLocation: 'end' as const,
        nameGap: 8,
        nameTextStyle: {
          color: theme.axis,
          fontSize: AXIS_NAME_SIZE_PX,
          align: right ? ('left' as const) : ('right' as const),
          padding: right ? [0, 0, 0, AXIS_LABEL_MARGIN_PX] : [0, AXIS_LABEL_MARGIN_PX, 0, 0],
        },
        nameTruncate: { maxWidth: OVERLAY_GUTTER_PX - AXIS_LABEL_MARGIN_PX },
        axisLabel: {
          ...labelStyle,
          showMinLabel: Boolean(extent),
          formatter: (value: number) => formatMeasurementValue(value),
          width: OVERLAY_GUTTER_PX - AXIS_LABEL_MARGIN_PX,
          overflow: 'truncate' as const,
        },
        axisPointer: { show: false },
      };
    }),
    series: [...series, ...markers, ...(events ? [events] : [])],
  };
}
