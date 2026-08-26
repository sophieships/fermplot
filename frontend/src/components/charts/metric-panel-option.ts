import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import type {
  DataZoomComponentOption,
  GridComponentOption,
  MarkAreaComponentOption,
  MarkLineComponentOption,
  TooltipComponentOption,
} from 'echarts/components';
import type { ComposeOption } from 'echarts/core';
import { baseSeries, baseValueAxis, CHART_ANIMATION } from '@/lib/chart-rules';
import { type ChartTheme, withAlpha } from '@/lib/chart-theme';
import { formatMeasurementValue } from '@/lib/format-measurement';
import type { Quality } from '@/lib/validation/common.schema';
import { type RunEventMarker, runEventMarkLine, RUN_EVENT_SERIES_ID } from './run-event-markers';

/**
 * One metric, one y axis, one panel (#568).
 *
 * The run page used to draw every variable on one chart: up to 23 series across four
 * stacked right-hand axes, mixed units sharing a scale, and a paged legend. A panel is the
 * opposite trade — it can only ever answer one question, so it answers it exactly: the
 * axis is the metric's own, the unit is in the card header above this canvas, and the x
 * domain is the grid's, identical on every panel so the row reads as one figure.
 *
 * Pure in `(data, ChartTheme)` like every other builder here (rule 5), so the geometry and
 * the colour assignment are unit-testable without a stylesheet.
 */
export type MetricPanelOption = ComposeOption<
  | DataZoomComponentOption
  | GridComponentOption
  | LineSeriesOption
  | MarkAreaComponentOption
  | MarkLineComponentOption
  | ScatterSeriesOption
  | TooltipComponentOption
>;

/** Plot height, in px. The design's panel geometry is the same at every breakpoint. */
export const PANEL_PLOT_HEIGHT_PX = 150;
/** Band below the plot for the x tick labels and the cursor chip. */
export const PANEL_X_AXIS_BAND_PX = 18;
/**
 * Gutter left of the plot for the y tick labels.
 *
 * The design says 34, sized to its four example metrics — all of them with round ranges
 * and two-digit ticks. Real fermPlot data does not oblige: a controlled variable is a
 * *flat* series, and `scale: true` on a flat series gives ECharts a degenerate extent
 * which it nices into `36.98 / 37.00 / 37.02`. Five glyphs of mono at 12px do not fit in
 * 34px, and `containLabel: false` clips rather than shrinks — a temperature axis read
 * `6.98`, which is not a wrong layout, it is a wrong number.
 *
 * 44 fits five glyphs. Fixed rather than measured, because a gutter that varied per panel
 * would put each panel's `0 h` at a different screen x and the row would stop reading
 * across.
 */
export const PANEL_Y_GUTTER_PX = 44;
/** Room above the plot, so a rotated event label is not clipped by the canvas edge. */
const PANEL_TOP_PX = 8;
const PANEL_RIGHT_PX = 8;

/** The canvas a panel gives ECharts. Skeleton and failed panels reserve the same box. */
export const PANEL_CHART_HEIGHT_PX = PANEL_TOP_PX + PANEL_PLOT_HEIGHT_PX + PANEL_X_AXIS_BAND_PX;

/** Tick and cursor-chip type size, in px. */
const PANEL_LABEL_SIZE_PX = 12;

/** Opacity of the production phase band: `--event` at 4%, and nothing else on the page. */
const PHASE_BAND_ALPHA = 0.04;

/** Assay marker radii, from the design: filled for good, hollow for anything flagged. */
const ASSAY_GOOD_RADIUS_PX = 2.6;
const ASSAY_FLAGGED_RADIUS_PX = 3.2;

/** How the x axis is labelled. The domain is elapsed hours either way. */
export type RunTimeAxisMode = 'relative' | 'clock';

export interface MetricPanelAssayPoint {
  /** Elapsed hours from the run's start, the same axis the line is plotted on. */
  hours: number;
  value: number;
  quality: Quality;
}

export interface MetricPanelPhaseBand {
  from: number;
  to: number;
}

export interface MetricPanelInput {
  /** Display name. The visible title is the card header's; this reaches the axis pointer. */
  metricName: string;
  unit: string | null;
  /** `[elapsedHours, value]`, ascending. A null value is a gap and is drawn as one. */
  points: readonly [number, number | null][];
  /** Offline results for this metric, drawn as discrete markers and never joined. */
  assayPoints: readonly MetricPanelAssayPoint[];
  events: readonly RunEventMarker[];
  /**
   * The production window, or null when the run declares no phases.
   *
   * Production only: the batch phase is the run's ordinary state and banding it would
   * shade the whole plot. The band is the third and last thing on this page allowed to be
   * `--event` orange.
   */
  productionBand: MetricPanelPhaseBand | null;
  /** Shared by every panel in the grid, so one t means one place on all of them. */
  xDomain: [number, number];
  xMode: RunTimeAxisMode;
  /** Epoch ms of elapsed hour 0, for the clock-time labels. Null → hours, whatever the mode. */
  runStartMs: number | null;
  /** Colour slot. The chip swatch, the panel swatch and this line are the same slot. */
  slot: number;
  theme: ChartTheme;
}

/** `--chart-1..8`, cycling. Colour is plot order, never a metric's identity (rule 4). */
export function panelSlotColor(slot: number, theme: ChartTheme): string {
  return theme.series[slot % theme.series.length];
}

/** Wall-clock text for an elapsed hour, in the reader's own zone. */
export function clockLabel(hours: number, runStartMs: number): string {
  const at = new Date(runStartMs + hours * 3_600_000);
  return at.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/**
 * The x tick label for `hours` under the current mode.
 *
 * Clock time is a label swap and not a second axis, which is what keeps the panels'
 * domains identical: every panel still plots elapsed hours, and only the words change.
 */
export function panelXAxisLabel(
  hours: number,
  xMode: RunTimeAxisMode,
  runStartMs: number | null
): string {
  if (xMode === 'clock' && runStartMs !== null) return clockLabel(hours, runStartMs);
  // Whole hours: a run's x axis is read as a duration, and a tick is a round number on it.
  return String(Math.round(hours));
}

/**
 * The annotation layer: event rules, and the production band behind them.
 *
 * Its own series, carrying no data, for the reason `run-event-markers.ts` gives — events
 * belong to the run, not to whichever curve happens to be drawn first, so hanging them off
 * `series[0]` loses them the moment that series is hidden. Here it also means a panel with
 * no line at all (an assay-only metric) still gets its rules and its band.
 */
function panelAnnotationSeries(
  input: MetricPanelInput
): (LineSeriesOption & { id: string }) | undefined {
  const markLine = runEventMarkLine(input.events, input.theme);
  const band = input.productionBand;
  if (!markLine && !band) return undefined;

  const markArea: MarkAreaComponentOption | undefined = band
    ? {
        silent: true,
        animation: CHART_ANIMATION,
        itemStyle: { color: withAlpha(input.theme.event, PHASE_BAND_ALPHA) },
        data: [[{ xAxis: band.from }, { xAxis: band.to }]],
      }
    : undefined;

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
    // 1px solid rather than the comparison chart's dashed 1.5: at 313x150 a dashed rule
    // reads as a dotted series, and there are four of them on every panel of the grid.
    ...(markLine
      ? {
          markLine: {
            ...markLine,
            lineStyle: { ...markLine.lineStyle, type: 'solid', width: 1 },
          },
        }
      : {}),
    ...(markArea ? { markArea } : {}),
  };
}

/** Offline results, split by quality so the flagged ones are a different mark, not a colour. */
function assaySeries(input: MetricPanelInput): ScatterSeriesOption[] {
  if (input.assayPoints.length === 0) return [];
  const color = panelSlotColor(input.slot, input.theme);
  const good = input.assayPoints.filter((point) => point.quality === 'good');
  const flagged = input.assayPoints.filter((point) => point.quality !== 'good');

  const series: ScatterSeriesOption[] = [];
  if (good.length > 0) {
    series.push({
      name: `${input.metricName} (assay)`,
      type: 'scatter',
      data: good.map((point) => [point.hours, point.value]),
      symbolSize: ASSAY_GOOD_RADIUS_PX * 2,
      animation: CHART_ANIMATION,
      // The `--card` ring is what keeps a marker readable where it sits on the line.
      itemStyle: { color, borderColor: input.theme.card, borderWidth: 1 },
    });
  }
  if (flagged.length > 0) {
    series.push({
      name: `${input.metricName} (assay, flagged)`,
      type: 'scatter',
      data: flagged.map((point) => [point.hours, point.value]),
      symbolSize: ASSAY_FLAGGED_RADIUS_PX * 2,
      animation: CHART_ANIMATION,
      // Hollow, not a second colour: the flag has to survive a greyscale print and a
      // reader who cannot tell the two hues apart.
      itemStyle: { color: 'transparent', borderColor: color, borderWidth: 1.4 },
    });
  }
  return series;
}

/**
 * The option for one panel.
 *
 * `group`-based linking (`echarts.connect`) is the caller's job: it is a property of the
 * instance, not of the option, and the grid is what knows which panels are siblings.
 */
export function buildMetricPanelOption(input: MetricPanelInput): MetricPanelOption {
  const { theme } = input;
  const color = panelSlotColor(input.slot, theme);
  const annotation = panelAnnotationSeries(input);

  const labelStyle = {
    color: theme.axis,
    fontFamily: theme.mono,
    fontSize: PANEL_LABEL_SIZE_PX,
  } as const;

  return {
    animation: CHART_ANIMATION,
    grid: {
      left: PANEL_Y_GUTTER_PX,
      right: PANEL_RIGHT_PX,
      top: PANEL_TOP_PX,
      bottom: PANEL_X_AXIS_BAND_PX,
      containLabel: false,
    },
    // No content: one hover card serves the whole grid (the design's, rendered in React),
    // and four ECharts tooltips for one cursor is four answers to one question. The axis
    // pointer itself stays — it is the cursor.
    tooltip: {
      trigger: 'axis',
      showContent: false,
    },
    // Zoom on one panel reaches the others through the connected group. Shift-scroll, not
    // scroll: a wheel over a grid of panels is the reader scrolling the page.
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
      // The domain is the grid's, so the panel must not nice it away from its neighbours'.
      scale: false,
      // Two or three round hours: at 313px wide, more collide.
      splitNumber: 3,
      splitLine: { show: false },
      axisTick: { show: false },
      axisLine: { lineStyle: { color: theme.border } },
      axisLabel: {
        ...labelStyle,
        hideOverlap: true,
        formatter: (value: number) => panelXAxisLabel(value, input.xMode, input.runStartMs),
      },
      // The cursor, declared on the axis rather than under `tooltip`: a pointer configured
      // through the tooltip is only collected while that tooltip is a live component, and
      // this one has no content to show. On the axis it is the axis's own pointer, and the
      // group forwards it to every sibling panel.
      axisPointer: {
        show: true,
        type: 'line',
        snap: true,
        // Solid, per the design. ECharts' own default is dashed, which on a panel this
        // size is hard to tell from a series drawn with a gap.
        lineStyle: { color: theme.primary, width: 1, type: 'solid' },
        label: {
          show: true,
          backgroundColor: theme.primary,
          color: theme.primaryForeground,
          fontFamily: theme.mono,
          fontSize: PANEL_LABEL_SIZE_PX,
          padding: [2, 4],
          formatter: ({ value }: { value: string | number | Date }) =>
            `${panelXAxisLabel(Number(value), input.xMode, input.runStartMs)}${
              input.xMode === 'relative' ? ' h' : ''
            }`,
        },
      },
    },
    yAxis: {
      // Rule 2: the extent is the metric's own. pH lives in 6.6-7.2 and a zero anchor
      // would flatten it into a line across the top of the panel.
      ...baseValueAxis(),
      splitNumber: 3,
      splitLine: { lineStyle: { color: theme.grid } },
      axisTick: { show: false },
      axisLine: { show: false },
      axisLabel: {
        ...labelStyle,
        showMinLabel: false,
        // Rule 3: four significant figures, so a raw float never reaches an axis. A label
        // that still will not fit truncates visibly rather than being sliced by the canvas
        // edge into a different number.
        formatter: (value: number) => formatMeasurementValue(value),
        width: PANEL_Y_GUTTER_PX - 8,
        overflow: 'truncate',
      },
      // One chip, on the axis the cursor is read against.
      axisPointer: { show: false },
    },
    series: [
      {
        ...baseSeries(),
        name: input.metricName,
        type: 'line',
        data: input.points.map(([hours, value]) => [hours, value]),
        // A panel is ~313px wide and a decimated series still holds hundreds of samples;
        // markers would be a band, not points. The one under the cursor is still drawn —
        // that is the dot the design puts on the linked cursor — so it is sized here.
        showSymbol: false,
        symbol: 'circle',
        symbolSize: 6,
        lineStyle: { width: 1.5 },
        itemStyle: { color },
        emphasis: {
          // The cursor's dot: `--card` ringed, so it reads on top of its own line.
          scale: false,
          itemStyle: { color, borderColor: theme.card, borderWidth: 1.5 },
        },
      },
      ...assaySeries(input),
      ...(annotation ? [annotation] : []),
    ],
  };
}
