import type { CustomSeriesOption, LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import type {
  DataZoomComponentOption,
  GridComponentOption,
  MarkAreaComponentOption,
  MarkLineComponentOption,
  TooltipComponentOption,
} from 'echarts/components';
import type { ComposeOption } from 'echarts/core';
import type { Censoring } from '@/lib/api/endpoints/samples';
import {
  baseLogAxis,
  baseSeries,
  baseValueAxis,
  CHART_ANIMATION,
  type ChartGapSpan,
  EVENT_BAND_ALPHA,
  GAP_SPAN_ALPHA,
  isLogDrawable,
  logSafeSeries,
  unplottableAxis,
} from '@/lib/chart-rules';
import { type ChartTheme, withAlpha } from '@/lib/chart-theme';
import {
  formatElapsedHours,
  formatMeasurementValue,
  formatTickValue,
} from '@/lib/format-measurement';
import { formatClock } from '@/lib/format-timestamp';
import { niceExtent, numericExtent } from '@/lib/numeric-extent';
import { nearestTemporalObservation } from '@/lib/temporal-nearest';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';
import { controlledYSpan, expandedYDomain } from './controlled-y-span';
import {
  AXIS_LABEL_MARGIN_PX,
  axisOriginLabel,
  hoursFromAxisName,
  PANEL_LABEL_SIZE_PX,
  PANEL_RIGHT_PX,
  PANEL_Y_GUTTER_PX,
  type RunEventMarker,
  tickGutterPx,
} from './event-label-placement';
import {
  ASSAY_GOOD_MARKER_PX,
  censoredAssaySeries,
  type FlaggedPoint,
  flaggedAssaySeries,
  flaggedPointSeries,
} from './flagged-markers';
import { isolatedPointSeries, LINE_SYMBOL_SIZE_PX } from './isolated-point-markers';
import {
  PANEL_TOP_PX,
  PANEL_X_AXIS_BAND_PX,
  SERIES_LINE_WIDTH_PX,
  seriesLineDash,
} from './panel-style';
import {
  type EventAnnotationSeries,
  eventAnnotationSeries,
  RUN_EVENT_SERIES_ID,
} from './run-event-markers';

/** The ECharts option for one metric panel: one metric on its own y axis (#568). */
export type MetricPanelOption = ComposeOption<
  | CustomSeriesOption
  | DataZoomComponentOption
  | GridComponentOption
  | LineSeriesOption
  | MarkAreaComponentOption
  | MarkLineComponentOption
  | ScatterSeriesOption
  | TooltipComponentOption
>;

/** The design's desktop panel width. */
export const PANEL_WIDTH = 313;
export const AXIS_NAME_SIZE_PX = 11;
const X_AXIS_NAME_GAP_PX = 22;
const Y_AXIS_NAME_GAP_PX = 8;

const PHASE_BAND_ALPHA = 0.04;

/** X axis label mode; the domain is elapsed hours either way. */
export type RunTimeAxisMode = 'relative' | 'clock';

/** Y axis scale, per metric. Absent is linear (#803). */
export type YAxisScale = 'linear' | 'log';

export interface MetricPanelAssayPoint {
  hours: number;
  value: number;
  quality: Quality;
  /** Set when `value` is a censored result's bound, not a measured value. */
  censoring?: Censoring;
  /** Set when `value` is the analyte's canonical value: the unit it is in, and as reported. */
  unit?: string | null;
  reported?: { value: number; unit: string | null };
  /** The sample the result was measured on, which tells points of one marker group apart. */
  observation?: string;
}

export type MetricPanelFlaggedPoint = FlaggedPoint;

export interface MetricPanelPhaseBand {
  from: number;
  to: number;
}

/** One event's min–max span across a cohort; `from === to` draws as a rule (#569). */
export interface MetricPanelEventBand {
  label: string;
  from: number;
  to: number;
  /** Every run on the time axis records the event. */
  everyRun?: boolean;
  /** The event's catalogue code, as on `RunEventMarker`. */
  kind?: string;
}

export interface MetricPanelSeriesInput {
  key: string;
  name: string;
  slot: number;
  /** Stroke pattern index for series that share a color. Absent is solid. */
  dash?: number;
  /** Faded behind a highlighted run. */
  dimmed?: boolean;
  /** Ascending by hours; a null value is drawn as a gap. */
  points: readonly [number, number | null][];
  gapSpans: readonly ChartGapSpan[];
  assayPoints?: readonly MetricPanelAssayPoint[];
  /** Required: an omitted list draws a `suspect` or `bad` point as ordinary data. */
  flaggedPoints: readonly MetricPanelFlaggedPoint[];
}

export interface MetricPanelInput {
  metricName: string;
  unit: string | null;
  /** Single-curve shorthand; ignored when `series` is given. */
  points?: readonly [number, number | null][];
  gapSpans?: readonly ChartGapSpan[];
  assayPoints?: readonly MetricPanelAssayPoint[];
  /** The shorthand curve's flagged points, ignored when `series` is given. Required either
   * way: an omitted list draws a `suspect` or `bad` point as ordinary data. */
  flaggedPoints: readonly MetricPanelFlaggedPoint[];
  series?: readonly MetricPanelSeriesInput[];
  events: readonly RunEventMarker[];
  eventBands?: readonly MetricPanelEventBand[];
  /** Named process-phase spans, shaded more faintly than an event span. */
  phaseBands?: readonly MetricPanelEventBand[];
  productionBand: MetricPanelPhaseBand | null;
  xDomain: [number, number];
  /** The values the y axis must cover; omitted, the plotted values inside `xDomain`. */
  yDomain?: [number, number] | null;
  xMode: RunTimeAxisMode;
  /** What the x axis measures in relative mode; clock mode is always 'Clock time'. */
  xAxisName?: string;
  /** The hours count from an event the caller chose, which `xAxisName` names: no event at
   * hour 0 renames the axis. */
  alignedToEvent?: boolean;
  /** Epoch ms of elapsed hour 0; null falls back to hour labels in either mode. */
  clockOriginMs: number | null;
  /** Clock axis labels are formatted in this zone; omitted, the viewer's own. */
  clock?: ClockZone;
  /** Ignored when `series` is given. */
  slot?: number;
  /** Defaults to linear; on `log` the axis is base 10 and nonpositive points are omitted. */
  yScale?: YAxisScale;
  /** The y gutter a linked group shares (`panelGutterPx`); omitted, the panel's own. */
  gutterPx?: number;
  theme: ChartTheme;
}

/** The fields the curve list is read from, so a caller without a theme can read them too. */
export type MetricPanelSeriesSource = Pick<
  MetricPanelInput,
  'metricName' | 'points' | 'gapSpans' | 'assayPoints' | 'flaggedPoints' | 'series' | 'slot'
>;

/** The curves a panel draws: its `series` list, or the single-curve shorthand. */
export function metricPanelSeriesInputs(
  input: MetricPanelSeriesSource
): readonly MetricPanelSeriesInput[] {
  if (input.series) return input.series;
  return [
    {
      key: input.metricName,
      name: input.metricName,
      slot: input.slot ?? 0,
      points: input.points ?? [],
      gapSpans: input.gapSpans ?? [],
      assayPoints: input.assayPoints ?? [],
      flaggedPoints: input.flaggedPoints,
    },
  ];
}

/**
 * The time of the panel's plotted observation nearest `hours` within the visible `window`;
 * `hours` when the window holds none.
 */
export function nearestPlottedHours(
  input: MetricPanelSeriesSource,
  hours: number,
  window: readonly [number, number],
  additionalHours: readonly number[] = []
): number {
  const times = plottedHours(input, window, additionalHours);
  return nearestTemporalObservation(times, hours, 0, (at) => at).observationHours ?? hours;
}

export function plottedHours(
  input: MetricPanelSeriesSource,
  window: readonly [number, number],
  additionalHours: readonly number[] = []
) {
  return [
    ...metricPanelSeriesInputs(input).flatMap((entry) => [
      ...entry.points.filter(([, value]) => value !== null).map(([at]) => at),
      ...(entry.assayPoints ?? []).map((point) => point.hours),
    ]),
    ...additionalHours,
  ].filter((at) => at >= window[0] && at <= window[1]);
}

/** What a log axis would leave out of this panel, and what it would still draw. */
export interface MetricPanelLogOmissions {
  omitted: number;
  drawn: number;
}

interface LogSafePanel extends MetricPanelLogOmissions {
  series: MetricPanelSeriesInput[];
}

// New arrays throughout: the caller's points are the stored readings, and a log axis is a
// display choice that must never reach them.
function logSafePanelSeries(plotted: readonly MetricPanelSeriesInput[]): LogSafePanel {
  let omitted = 0;
  let drawn = 0;
  const series = plotted.map((entry) => {
    const line = logSafeSeries(entry.points);
    const assayPoints = (entry.assayPoints ?? []).filter((point) => isLogDrawable(point.value));
    const flaggedPoints = entry.flaggedPoints.filter((point) => isLogDrawable(point.value));
    // Flagged markers annotate readings already in the curve; counting them duplicates data.
    omitted += line.omitted + ((entry.assayPoints ?? []).length - assayPoints.length);
    drawn += line.points.filter(([, value]) => value !== null).length + assayPoints.length;
    return { ...entry, points: line.points, assayPoints, flaggedPoints };
  });
  return { series, omitted, drawn };
}

/**
 * The counts the panel states beside a log axis. Read off the same points the option draws,
 * whatever `yScale` says, so the component never rebuilds the option to count them.
 */
export function metricPanelLogOmissions(input: MetricPanelSeriesSource): MetricPanelLogOmissions {
  const { omitted, drawn } = logSafePanelSeries(metricPanelSeriesInputs(input));
  return { omitted, drawn };
}

export function panelSlotColor(slot: number, theme: ChartTheme): string {
  return theme.series[slot % theme.series.length];
}

/** IANA zone a clock axis is labelled in. */
export interface ClockZone {
  timeZone: string;
}

/** An omitted `clock` labels in the viewer's own zone, which is what a panel on screen
 *  means; saved evidence passes its own so it reads the same on every desk. */
export function clockLabel(hours: number, clockOriginMs: number, clock?: ClockZone): string {
  return formatClock(new Date(clockOriginMs + hours * 3_600_000), { timeZone: clock?.timeZone });
}

/** `clockLabel` followed by the zone it is read in, for a timestamp shown away from the axis. */
export function zonedClockLabel(hours: number, clockOriginMs: number, clock?: ClockZone): string {
  return formatClock(new Date(clockOriginMs + hours * 3_600_000), {
    timeZone: clock?.timeZone,
    zoned: true,
  });
}

/** ECharts formats elapsed ticks from the current scale, including after zoom. */
export function panelXAxisTickFormatter(
  xMode: RunTimeAxisMode,
  clockOriginMs: number | null,
  clock?: ClockZone
): ((hours: number) => string) | undefined {
  return xMode === 'clock' && clockOriginMs !== null
    ? (hours) => clockLabel(hours, clockOriginMs, clock)
    : undefined;
}

/** The crosshair badge uses the same time precision as the hover card. */
export function panelCursorLabel(
  hours: number,
  xMode: RunTimeAxisMode,
  clockOriginMs: number | null,
  clock?: ClockZone
): string {
  if (xMode === 'clock' && clockOriginMs !== null) return clockLabel(hours, clockOriginMs, clock);
  return formatElapsedHours(hours);
}

// Own data-less series: a markLine on `series[0]` disappears when that series is
// hidden, and an assay-only panel has no line series at all.
function bandStarts(bands: readonly MetricPanelEventBand[] | undefined): RunEventMarker[] {
  return (bands ?? []).map((band) => ({
    hours: band.from,
    label: band.label,
    ...(band.kind === undefined ? {} : { kind: band.kind }),
  }));
}

/** Every event and phase start the panel draws, which the hover card can name. */
export function panelEventMarkers(
  input: Pick<MetricPanelInput, 'events' | 'eventBands' | 'phaseBands'>
): RunEventMarker[] {
  return [...input.events, ...bandStarts(input.eventBands), ...bandStarts(input.phaseBands)];
}

/**
 * The events that can name the time axis. A cohort band counts only when every run records
 * the event and it is one rule: otherwise some run's hours do not count from it.
 */
export function axisOriginCandidates(
  events: readonly RunEventMarker[],
  bands: readonly MetricPanelEventBand[] | undefined
): RunEventMarker[] {
  return [
    ...events,
    ...bandStarts(bands?.filter((band) => band.everyRun && band.from === band.to)),
  ];
}

function panelAnnotationSeries(
  input: MetricPanelInput,
  markers: readonly RunEventMarker[],
  axisOrigin: string | null
): EventAnnotationSeries | undefined {
  const bands = input.eventBands ?? [];
  const phases = input.phaseBands ?? [];
  const phase = input.productionBand;
  const gaps = metricPanelSeriesInputs(input).flatMap((entry) => entry.gapSpans);

  const shaded: { name: string; from: number; to: number; color: string; alpha: number }[] = [
    ...(phase
      ? [
          {
            name: 'Production phase',
            from: phase.from,
            to: phase.to,
            color: input.theme.event,
            alpha: PHASE_BAND_ALPHA,
          },
        ]
      : []),
    ...phases.map((band) => ({
      name: band.label,
      from: band.from,
      to: band.to,
      color: input.theme.event,
      alpha: PHASE_BAND_ALPHA,
    })),
    ...bands
      .filter((band) => band.to > band.from)
      .map((band) => ({
        name: band.label,
        from: band.from,
        to: band.to,
        color: input.theme.event,
        alpha: EVENT_BAND_ALPHA,
      })),
    ...gaps.map((gap) => ({
      name: 'Data gap',
      from: gap.from,
      to: gap.to,
      color: input.theme.mutedForeground,
      alpha: GAP_SPAN_ALPHA,
    })),
  ];
  // ECharts reads a markArea item style from the pair's first point, which is what lets
  // one markArea hold bands of different alpha.
  const areas: MarkAreaDatum[] = shaded.map((band) => [
    { name: band.name, xAxis: band.from, itemStyle: bandStyle(band.color, band.alpha) },
    { xAxis: band.to },
  ]);

  const markArea: MarkAreaComponentOption | undefined =
    areas.length > 0
      ? { silent: true, label: { show: false }, animation: CHART_ANIMATION, data: areas }
      : undefined;

  return eventAnnotationSeries({
    id: RUN_EVENT_SERIES_ID,
    markers,
    theme: input.theme,
    axisOrigin,
    markArea,
  });
}

/** ECharts does not export this type, so it is derived from the option. */
type MarkAreaDatum = NonNullable<MarkAreaComponentOption['data']>[number];

function bandStyle(color: string, alpha: number): { color: string } {
  return { color: withAlpha(color, alpha) };
}

export function assaySeries(
  entry: Pick<MetricPanelSeriesInput, 'name' | 'slot' | 'assayPoints'>,
  theme: ChartTheme
): ScatterSeriesOption[] {
  const points = entry.assayPoints ?? [];
  if (points.length === 0) return [];
  const color = panelSlotColor(entry.slot, theme);
  const measured = points.filter((point) => !point.censoring);
  const good = measured.filter((point) => point.quality === 'good');
  const flagged = measured.filter((point) => point.quality !== 'good');

  const series: ScatterSeriesOption[] = [];
  if (good.length > 0) {
    series.push({
      name: `${entry.name} (assay)`,
      type: 'scatter',
      data: good.map((point) => [point.hours, point.value]),
      symbolSize: ASSAY_GOOD_MARKER_PX,
      animation: CHART_ANIMATION,
      itemStyle: { color, borderColor: theme.card, borderWidth: 1 },
    });
  }
  series.push(...flaggedAssaySeries(`${entry.name} (assay)`, flagged, color));
  series.push(...censoredAssaySeries(`${entry.name} (assay)`, points, color));
  return series;
}

const DIMMED_SERIES_OPACITY = 0.15;

/**
 * `false` sets full opacity explicitly: Compare merges the result into a live chart, so a run
 * leaving the dimmed set must be told to return to full opacity. `undefined` leaves the series as built.
 */
export function dimSeries(series: LineSeriesOption, dimmed: boolean | undefined): LineSeriesOption;
export function dimSeries(
  series: ScatterSeriesOption,
  dimmed: boolean | undefined
): ScatterSeriesOption;
export function dimSeries(
  series: LineSeriesOption | ScatterSeriesOption,
  dimmed: boolean | undefined
): LineSeriesOption | ScatterSeriesOption;
export function dimSeries(
  series: LineSeriesOption | ScatterSeriesOption,
  dimmed: boolean | undefined
): LineSeriesOption | ScatterSeriesOption {
  if (dimmed === undefined) return series;
  const opacity = dimmed ? DIMMED_SERIES_OPACITY : 1;
  const markArea: Pick<LineSeriesOption, 'markArea'> = series.markArea?.data
    ? {
        markArea: {
          ...series.markArea,
          data: series.markArea.data.map((pair) =>
            Array.isArray(pair)
              ? [{ ...pair[0], itemStyle: { ...pair[0].itemStyle, opacity } }, pair[1]]
              : pair
          ),
        },
      }
    : {};
  const shared = {
    itemStyle: { ...series.itemStyle, opacity },
    ...markArea,
    z: dimmed ? 1 : (series.z ?? 2),
  };
  if (series.type === 'line') {
    return {
      ...series,
      lineStyle: { ...series.lineStyle, opacity },
      ...shared,
    };
  }
  return { ...series, ...shared };
}

function lineSeries(entry: MetricPanelSeriesInput, theme: ChartTheme): LineSeriesOption {
  const color = panelSlotColor(entry.slot, theme);
  const dash = seriesLineDash(entry.dash);
  return {
    ...baseSeries(),
    name: entry.name,
    type: 'line',
    data: entry.points.map(([hours, value]) => [hours, value]),
    // ECharts uses the line symbol for the cursor dot even with showSymbol false.
    showSymbol: false,
    symbol: 'circle',
    symbolSize: LINE_SYMBOL_SIZE_PX,
    lineStyle: dash
      ? { width: SERIES_LINE_WIDTH_PX, type: dash, cap: 'round' }
      : { width: SERIES_LINE_WIDTH_PX },
    itemStyle: { color },
    emphasis: {
      scale: false,
      itemStyle: { color, borderColor: theme.card, borderWidth: 1.5 },
    },
  };
}

function plottedValueExtent(
  plotted: readonly MetricPanelSeriesInput[],
  [from, to]: readonly [number, number]
): [number, number] | null {
  const inWindow = (hours: number) => hours >= from && hours <= to;
  return numericExtent(
    plotted.flatMap((entry) => [
      ...entry.points.flatMap(([hours, value]) =>
        value !== null && Number.isFinite(value) && inWindow(hours) ? [value] : []
      ),
      ...[...(entry.assayPoints ?? []), ...entry.flaggedPoints].flatMap((point) =>
        inWindow(point.hours) ? [point.value] : []
      ),
    ])
  );
}

/** The x-axis title: the clock, or what the caller says the hours count from. */
export function panelXAxisName(
  xMode: RunTimeAxisMode,
  clockOriginMs: number | null,
  xAxisName = 'Elapsed hours'
): string {
  return xMode === 'clock' && clockOriginMs !== null ? 'Clock time' : xAxisName;
}

// ECharts computes log(0) for a nonpositive bound and for an axis with nothing drawable,
// which renders NaN ticks and an empty grid; the bound is dropped rather than clamped
// because a clamped bound is a number the data does not have.
function logAxisExtent(
  yDomain: [number, number] | null | undefined,
  drawn: number
): { min?: number; max?: number } {
  if (drawn === 0) return { min: 1, max: 10 };
  if (!yDomain) return {};
  return {
    ...(yDomain[0] > 0 ? { min: yDomain[0] } : {}),
    ...(yDomain[1] > 0 ? { max: yDomain[1] } : {}),
  };
}

/** The values a linear axis covers; null on a log axis and where nothing is plotted. */
function linearValueExtent(
  {
    yScale,
    yDomain,
    xDomain,
    metricName,
    unit,
  }: Pick<MetricPanelInput, 'yScale' | 'yDomain' | 'xDomain' | 'metricName' | 'unit'>,
  plotted: readonly MetricPanelSeriesInput[]
) {
  if (yScale === 'log') return null;
  const domain = yDomain ?? plottedValueExtent(plotted, xDomain);
  if (!domain) return null;
  const span = controlledYSpan([{ name: metricName, unit, series: plotted }], xDomain);
  return expandedYDomain(domain, span) ?? domain;
}

/** The y gutter one panel's tick labels need. A linked group uses its widest on every panel. */
export function panelGutterPx(input: Omit<MetricPanelInput, 'theme'>, mono = 'monospace'): number {
  const values = linearValueExtent(input, metricPanelSeriesInputs(input));
  return tickGutterPx(niceExtent(values), PANEL_Y_GUTTER_PX, mono);
}

export function insideTimeZoom(window?: readonly [number, number] | null): DataZoomComponentOption {
  return {
    type: 'inside',
    ...(window && { startValue: window[0], endValue: window[1] }),
    xAxisIndex: 0,
    zoomOnMouseWheel: true,
    moveOnMouseWheel: false,
    moveOnMouseMove: true,
    filterMode: 'filter',
  };
}

/** Layers a caller draws over the panel's own series. */
export type MetricPanelExtraSeries = (
  input: MetricPanelInput
) => (CustomSeriesOption | LineSeriesOption | ScatterSeriesOption)[];

/** The option for one panel. Linking panels (`echarts.connect`) is the caller's job. */
export function buildMetricPanelOption(
  input: MetricPanelInput,
  extraSeries?: MetricPanelExtraSeries
): MetricPanelOption & { grid: { left: number } } {
  const { theme } = input;
  const log = input.yScale === 'log';
  const safe = log ? logSafePanelSeries(metricPanelSeriesInputs(input)) : null;
  const drawable = safe ? safe.series : metricPanelSeriesInputs(input);
  const clockAxis = input.xMode === 'clock' && input.clockOriginMs !== null;
  const axisOrigin =
    clockAxis || input.alignedToEvent
      ? null
      : axisOriginLabel(axisOriginCandidates(input.events, input.eventBands));
  const annotation = panelAnnotationSeries(input, panelEventMarkers(input), axisOrigin);
  const values = linearValueExtent(input, drawable);
  const yExtent = niceExtent(values);
  const unplottable = values !== null && yExtent === null;
  const plotted = unplottable
    ? drawable.map((entry) => ({ ...entry, points: [], assayPoints: [], flaggedPoints: [] }))
    : drawable;
  const gutter = input.gutterPx ?? tickGutterPx(yExtent, PANEL_Y_GUTTER_PX, theme.mono);

  const labelStyle = {
    color: theme.axis,
    fontFamily: theme.mono,
    fontSize: PANEL_LABEL_SIZE_PX,
  } as const;

  return {
    animation: CHART_ANIMATION,
    grid: {
      left: gutter,
      right: PANEL_RIGHT_PX,
      top: PANEL_TOP_PX,
      bottom: PANEL_X_AXIS_BAND_PX,
      outerBoundsMode: 'none',
    },
    // No content: the grid renders its own hover card in React. No mouse trigger: a linked
    // group re-dispatches the hovered panel's pointer to each panel by that panel's own
    // series and data index, so each panel lands on its own data (#1267); `showChartCursor`
    // draws the shared time on every panel instead.
    tooltip: {
      trigger: 'axis',
      showContent: false,
      triggerOn: 'none',
    },
    dataZoom: [insideTimeZoom()],
    xAxis: {
      type: 'value',
      min: input.xDomain[0],
      max: input.xDomain[1],
      // The domain is shared by the grid; nicing it would misalign the panels.
      scale: false,
      splitNumber: 5,
      splitLine: { show: false },
      axisTick: { show: false },
      axisLine: { onZero: false, lineStyle: { color: theme.border } },
      name: axisOrigin
        ? hoursFromAxisName(axisOrigin)
        : panelXAxisName(input.xMode, input.clockOriginMs, input.xAxisName),
      nameLocation: 'middle',
      nameGap: X_AXIS_NAME_GAP_PX,
      nameMoveOverlap: false,
      nameTextStyle: { color: theme.axis, fontSize: AXIS_NAME_SIZE_PX },
      axisLabel: {
        ...labelStyle,
        hideOverlap: true,
        // With a hard `max` ECharts labels the domain end as well as the last round tick,
        // and at 313px they collide (`60 64`).
        showMaxLabel: false,
        formatter: panelXAxisTickFormatter(input.xMode, input.clockOriginMs, input.clock),
      },
      // On the axis, not under `tooltip`: ECharts only collects a tooltip-configured
      // pointer while that tooltip shows content, and this one shows none.
      axisPointer: {
        show: true,
        type: 'line',
        // The hovered panel snaps the shared time itself (`nearestPlottedHours`); snapping here
        // would move every other panel to its own nearest point.
        snap: false,
        lineStyle: { color: theme.primary, width: 1, type: 'solid' },
        label: {
          show: true,
          backgroundColor: theme.primary,
          color: theme.primaryForeground,
          fontFamily: theme.mono,
          fontSize: PANEL_LABEL_SIZE_PX,
          padding: [2, 4],
          formatter: ({ value }: { value: string | number | Date }) =>
            panelCursorLabel(Number(value), input.xMode, input.clockOriginMs, input.clock),
        },
      },
    },
    yAxis: {
      ...(log ? baseLogAxis() : baseValueAxis()),
      ...(log ? logAxisExtent(input.yDomain, safe?.drawn ?? 0) : (yExtent ?? {})),
      splitNumber: 3,
      splitLine: { lineStyle: { color: theme.grid } },
      axisTick: { show: false },
      axisLine: { onZero: false, show: false },
      // The panel heading names the metric; a dimensionless one has no axis title.
      name: formatUnitSymbol(input.unit) ?? undefined,
      nameLocation: 'end',
      nameGap: Y_AXIS_NAME_GAP_PX,
      nameTextStyle: {
        color: theme.axis,
        fontSize: AXIS_NAME_SIZE_PX,
        align: 'right',
        padding: [0, AXIS_LABEL_MARGIN_PX, 0, 0],
      },
      nameTruncate: { maxWidth: gutter - AXIS_LABEL_MARGIN_PX },
      axisLabel: {
        ...labelStyle,
        // A rounded minimum is a tick like any other; a log minimum is a data bound.
        showMinLabel: yExtent !== null,
        formatter: (value: number) =>
          log ? formatMeasurementValue(value) : formatTickValue(value, yExtent?.interval),
        // A label wider than the gutter must truncate visibly; clipping at the canvas
        // edge turns it into a different number.
        width: gutter - AXIS_LABEL_MARGIN_PX,
        overflow: 'truncate',
      },
      axisPointer: { show: false },
      ...(unplottable ? unplottableAxis(theme.axis) : {}),
    },
    series: [
      ...plotted.map((entry) => dimSeries(lineSeries(entry, theme), entry.dimmed)),
      ...plotted.flatMap((entry) =>
        isolatedPointSeries(
          entry.points,
          { name: entry.name, color: panelSlotColor(entry.slot, theme) },
          entry.flaggedPoints
        ).map((series) => dimSeries(series, entry.dimmed))
      ),
      ...plotted.flatMap((entry) =>
        assaySeries(entry, theme).map((series) => dimSeries(series, entry.dimmed))
      ),
      ...plotted.flatMap((entry) =>
        flaggedPointSeries(entry.name, entry.flaggedPoints, panelSlotColor(entry.slot, theme)).map(
          (series) => dimSeries(series, entry.dimmed)
        )
      ),
      ...(annotation ? [annotation] : []),
      ...(extraSeries?.(input) ?? []),
    ],
  };
}
