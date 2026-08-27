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
import {
  PANEL_LABEL_SIZE_PX,
  PANEL_RIGHT_PX,
  PANEL_Y_GUTTER_PX,
  placeEventLabels,
} from './event-label-placement';
import { RUN_EVENT_SERIES_ID, type RunEventMarker, runEventMarkLine } from './run-event-markers';


/**
 * One metric, one y axis, one panel (#568).
 *
 * The run page used to draw every variable on one chart: up to 23 series across four
 * stacked right-hand axes, mixed units sharing a scale, and a paged legend. A panel is the
 * opposite trade — it can only ever answer one question, so it answers it exactly: the
 * axis is the metric's own, the unit is in the card header above this canvas, and the x
 * domain is the grid's, identical on every panel so the row reads as one figure.
 *
 * Pure in `(data, width, ChartTheme)` like every other builder here (rule 5), so the
 * geometry and the colour assignment are unit-testable without a stylesheet.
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
/** Design desktop width, used until a live panel has measured its own canvas. */
export const PANEL_WIDTH = 313;
/** Band below the plot for the x tick labels and the cursor chip. */
export const PANEL_X_AXIS_BAND_PX = 18;
/** Room above the plot, so a rotated event label is not clipped by the canvas edge. */
const PANEL_TOP_PX = 8;

/** The canvas a panel gives ECharts. Skeleton and failed panels reserve the same box. */
export const PANEL_CHART_HEIGHT_PX = PANEL_TOP_PX + PANEL_PLOT_HEIGHT_PX + PANEL_X_AXIS_BAND_PX;

/** Opacity of the production phase band: `--event` at 4%, and nothing else on the page. */
const PHASE_BAND_ALPHA = 0.04;

/**
 * Opacity of a Compare event band: `--event` at 6%.
 *
 * Two points above the phase band because it is the only band on that screen — Compare
 * drops phase bands, since phase boundaries differ per run and six shaded windows behind
 * six curves is not a reading.
 */
const EVENT_BAND_ALPHA = 0.06;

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

/**
 * One event across a whole cohort, as the span its members disagree over (#569).
 *
 * Compare plots six runs on one panel, and six inductions would be six orange rules on
 * every panel of the grid. The band is the cohort's min–max for that event type, with the
 * leading edge where the earliest run did it; a cohort that agrees exactly — every run
 * aligned to its own induction — collapses to `from === to`, which draws as the rule it is.
 */
export interface MetricPanelEventBand {
  label: string;
  from: number;
  to: number;
}

/** One curve on a panel. Compare gives a panel one of these per cohort run. */
export interface MetricPanelSeriesInput {
  /** Stable across renders and unique within the panel — the run id on Compare. */
  key: string;
  /** What the series is called: the metric on Run detail, the run on Compare. */
  name: string;
  /** Colour slot. On Compare this is the run's, and it is the same on every panel. */
  slot: number;
  /**
   * Drawn dashed rather than solid.
   *
   * Compare's palette holds eight slots and its cohort holds twelve, so runs 7–12 reuse
   * the eight colours dashed — and the run's own chip states the dash, because a line
   * style is not readable from a 12×3 swatch.
   */
  dashed?: boolean;
  /** `[hours, value]`, ascending. A null value is a gap and is drawn as one. */
  points: readonly [number, number | null][];
  /** Offline results, drawn as discrete markers and never joined. */
  assayPoints?: readonly MetricPanelAssayPoint[];
}

export interface MetricPanelInput {
  /** Display name. The visible title is the card header's; this reaches the axis pointer. */
  metricName: string;
  unit: string | null;
  /**
   * The single curve's points — the shorthand Run detail uses.
   *
   * Ignored when {@link MetricPanelInput.series} is given: a panel plots either one
   * metric's curve or a named list of them, never both.
   */
  points?: readonly [number, number | null][];
  /** Offline results for the single curve, drawn as markers and never joined. */
  assayPoints?: readonly MetricPanelAssayPoint[];
  /**
   * Every curve on this panel, when there is more than one.
   *
   * Absent, the panel is the one series `points`/`assayPoints`/`slot` describe, which is
   * how Run detail uses it. Present, it is the cohort — one series per run, each with its
   * own colour slot, and the shared y extent below is what makes the panels comparable.
   */
  series?: readonly MetricPanelSeriesInput[];
  events: readonly RunEventMarker[];
  /**
   * Event spans across a cohort, drawn as bands instead of per-run rules.
   *
   * Additive to `events`: a panel may have one or the other, and Compare has only these.
   */
  eventBands?: readonly MetricPanelEventBand[];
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
  /** Canvas width in px, used to place event labels against the rendered plot edges. */
  plotWidthPx: number;
  /**
   * The y extent every run on this metric shares, or null for the metric's own.
   *
   * Compare sets it to the union of the plotted runs so a panel can be read run to run;
   * Run detail leaves it null, because one curve against a domain wider than itself is a
   * flat line with empty space above it.
   */
  yDomain?: [number, number] | null;
  xMode: RunTimeAxisMode;
  /** Epoch ms of elapsed hour 0, for the clock-time labels. Null → hours, whatever the mode. */
  runStartMs: number | null;
  /** Colour slot of the single curve. Ignored when `series` is given. */
  slot?: number;
  theme: ChartTheme;
}

/** The curves a panel draws: its `series` list, or the single-curve shorthand. */
export function metricPanelSeriesInputs(
  input: MetricPanelInput
): readonly MetricPanelSeriesInput[] {
  if (input.series) return input.series;
  return [
    {
      key: input.metricName,
      name: input.metricName,
      slot: input.slot ?? 0,
      points: input.points ?? [],
      assayPoints: input.assayPoints ?? [],
    },
  ];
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
  const bands = input.eventBands ?? [];
  // A cohort band is one event, so its leading edge is a rule with the event's own label —
  // the same markLine the per-run events produce, from the earliest run in the cohort.
  const markers: RunEventMarker[] = [
    ...input.events,
    ...bands.map((band) => ({ hours: band.from, label: band.label })),
  ];
  const markLine = runEventMarkLine(markers, input.theme);
  const phase = input.productionBand;
  if (!markLine && !phase) return undefined;

  const shaded: { from: number; to: number; alpha: number }[] = [
    ...(phase ? [{ from: phase.from, to: phase.to, alpha: PHASE_BAND_ALPHA }] : []),
    // Zero-width bands are left out rather than drawn: a cohort that agrees on an event —
    // every run aligned to its own induction — has a rule at t, not a band of nothing.
    ...bands
      .filter((band) => band.to > band.from)
      .map((band) => ({ from: band.from, to: band.to, alpha: EVENT_BAND_ALPHA })),
  ];
  // A pair per band, and the pair's *first* point carries the style: one markArea can hold
  // both the phase window and the cohort's event bands only because ECharts reads the item
  // style per datum rather than per component.
  const areas: MarkAreaDatum[] = shaded.map((band) => [
    { xAxis: band.from, itemStyle: bandStyle(input.theme, band.alpha) },
    { xAxis: band.to },
  ]);

  const markArea: MarkAreaComponentOption | undefined =
    areas.length > 0 ? { silent: true, animation: CHART_ANIMATION, data: areas } : undefined;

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
            data: placeEventLabels(markers, input.xDomain, input.plotWidthPx).map(
              ({ hours, label, position, distance }) => ({
                xAxis: hours,
                name: label,
                label: { position, distance },
              })
            ),
          },
        }
      : {}),
    ...(markArea ? { markArea } : {}),
  };
}

/** One `markArea` entry. ECharts does not export the type, so it is named through the option. */
type MarkAreaDatum = NonNullable<MarkAreaComponentOption['data']>[number];

/** A band's fill, which is `--event` at the alpha its kind is allowed. */
function bandStyle(theme: ChartTheme, alpha: number): { color: string } {
  return { color: withAlpha(theme.event, alpha) };
}

/** Offline results, split by quality so the flagged ones are a different mark, not a colour. */
function assaySeries(entry: MetricPanelSeriesInput, theme: ChartTheme): ScatterSeriesOption[] {
  const points = entry.assayPoints ?? [];
  if (points.length === 0) return [];
  const color = panelSlotColor(entry.slot, theme);
  const good = points.filter((point) => point.quality === 'good');
  const flagged = points.filter((point) => point.quality !== 'good');

  const series: ScatterSeriesOption[] = [];
  if (good.length > 0) {
    series.push({
      name: `${entry.name} (assay)`,
      type: 'scatter',
      data: good.map((point) => [point.hours, point.value]),
      symbolSize: ASSAY_GOOD_RADIUS_PX * 2,
      animation: CHART_ANIMATION,
      // The `--card` ring is what keeps a marker readable where it sits on the line.
      itemStyle: { color, borderColor: theme.card, borderWidth: 1 },
    });
  }
  if (flagged.length > 0) {
    series.push({
      name: `${entry.name} (assay, flagged)`,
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

/** How a run 7–12 line is dashed: 6 on, 3 off, at the same 1.5px weight. */
const DASHED_SERIES_PATTERN: [number, number] = [6, 3];

/** One curve, in its own slot colour. */
function lineSeries(entry: MetricPanelSeriesInput, theme: ChartTheme): LineSeriesOption {
  const color = panelSlotColor(entry.slot, theme);
  return {
    ...baseSeries(),
    name: entry.name,
    type: 'line',
    data: entry.points.map(([hours, value]) => [hours, value]),
    // A panel is ~313px wide and a decimated series still holds hundreds of samples;
    // markers would be a band, not points. The one under the cursor is still drawn —
    // that is the dot the design puts on the linked cursor — so it is sized here.
    showSymbol: false,
    symbol: 'circle',
    symbolSize: 6,
    lineStyle: entry.dashed ? { width: 1.5, type: DASHED_SERIES_PATTERN } : { width: 1.5 },
    itemStyle: { color },
    emphasis: {
      // The cursor's dot: `--card` ringed, so it reads on top of its own line.
      scale: false,
      itemStyle: { color, borderColor: theme.card, borderWidth: 1.5 },
    },
  };
}

/**
 * The option for one panel.
 *
 * `group`-based linking (`echarts.connect`) is the caller's job: it is a property of the
 * instance, not of the option, and the grid is what knows which panels are siblings.
 */
export function buildMetricPanelOption(input: MetricPanelInput): MetricPanelOption {
  const { theme } = input;
  const plotted = metricPanelSeriesInputs(input);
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
        // The domain end is a hard `max`, so ECharts draws its label *and* the last round
        // tick, and at 313px they collide into `60 64`. The design labels neither the max
        // nor anything past the last round hour; the min stays, because `0 h` is where
        // every panel of the row starts and the shared axis is read from it.
        showMaxLabel: false,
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
      // An explicit domain overrides `scale`, which is how a Compare panel is comparable
      // run to run: every run on this metric is drawn against the cohort's own extent.
      ...(input.yDomain ? { min: input.yDomain[0], max: input.yDomain[1] } : {}),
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
      ...plotted.map((entry) => lineSeries(entry, theme)),
      ...plotted.flatMap((entry) => assaySeries(entry, theme)),
      ...(annotation ? [annotation] : []),
    ],
  };
}
