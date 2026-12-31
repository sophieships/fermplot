import type { CustomSeriesOption, LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import type {
  DataZoomComponentOption,
  GridComponentOption,
  MarkAreaComponentOption,
  MarkLineComponentOption,
  TooltipComponentOption,
} from 'echarts/components';
import type { ComposeOption } from 'echarts/core';
import { controlledYSpan, expandedYDomain } from '@/components/charts/controlled-y-span';
import {
  AXIS_LABEL_MARGIN_PX,
  axisOriginLabel,
  hoursFromAxisName,
  type RunEventMarker,
  tickGutterPx,
} from '@/components/charts/event-label-placement';
import { flaggedPointSeries } from '@/components/charts/flagged-markers';
import {
  isolatedPointSeries,
  LINE_SYMBOL_SIZE_PX,
} from '@/components/charts/isolated-point-markers';
import {
  AXIS_NAME_SIZE_PX,
  assaySeries,
  axisOriginCandidates,
  dimSeries,
  insideTimeZoom,
  type MetricPanelEventBand,
  panelCursorLabel,
  panelSlotColor,
  panelXAxisName,
  panelXAxisTickFormatter,
} from '@/components/charts/metric-panel-option';
import { EVENT_LABEL_STRIP_PX } from '@/components/charts/panel-style';
import {
  type EventAnnotationSeries,
  eventAnnotationSeries,
} from '@/components/charts/run-event-markers';
import {
  baseSeries,
  baseValueAxis,
  CHART_ANIMATION,
  type ChartGapSpan,
  EVENT_BAND_ALPHA,
  GAP_SPAN_ALPHA,
  unplottableAxis,
} from '@/lib/chart-rules';
import { type ChartTheme, withAlpha } from '@/lib/chart-theme';
import { formatTickValue } from '@/lib/format-measurement';
import {
  alignedNiceExtent,
  axisTicks,
  type NiceAxisExtent,
  niceExtent,
  numericExtent,
} from '@/lib/numeric-extent';
import { overlayRunLineWidth } from '@/lib/run-styles';
import { nearestTemporalObservation } from '@/lib/temporal-nearest';
import { formatUnitSymbol } from '@/lib/units';
import { MAX_OVERLAY_METRICS } from '@/lib/validation/runs.schema';
import {
  type CohortPlot,
  cohortPanelAlignedToEvent,
  cohortPanelXAxisName,
  cohortXDomain,
} from './compare-cohort';
import { bandsNarrowerThanHalf } from './compare-events';
import { treatmentChartSeries } from './treatment-chart';

export type CompareOverlayOption = ComposeOption<
  | CustomSeriesOption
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
const OVERLAY_Y_TICKS = 4;

export const OVERLAY_CHART_HEIGHT_PX =
  OVERLAY_TOP_PX + OVERLAY_PLOT_HEIGHT_PX + OVERLAY_X_AXIS_BAND_PX;

/** The time of the drawn sample nearest `hours` inside the visible window. */
export function nearestOverlayHours(
  panels: readonly CohortPlot[],
  hours: number,
  window: readonly [number, number]
): number {
  const times = panels
    .flatMap((panel) => panel.series.flatMap((entry) => entry.samples))
    .flatMap((sample) => (sample.value === null ? [] : [sample.hours]))
    .filter((at) => at >= window[0] && at <= window[1]);
  return nearestTemporalObservation(times, hours, 0, (at) => at).observationHours ?? hours;
}

/** The second plotted metric's line; the legend draws the same pattern. */
export const SECOND_METRIC_DASH: [number, number] = [3, 2.5];

export interface CompareOverlayInput {
  panels: readonly CohortPlot[];
  xDomain: [number, number];
  xMode: 'relative' | 'clock';
  clockOriginMs: number | null;
  eventBands: readonly MetricPanelEventBand[];
  theme: ChartTheme;
  /** Every other run is faded behind this one. */
  highlightRunId?: string | null;
}

/** The dash pattern of a plotted metric: the first is solid, the second dashed. */
export function overlayMetricDash(metricIndex: number): [number, number] | null {
  return metricIndex > 0 ? SECOND_METRIC_DASH : null;
}

/**
 * The first two metrics on the first metric's x axis, on one y axis when they share a unit.
 * Given the user's chosen metrics, that is all of them.
 */
export function overlayAxisGroup(panels: readonly CohortPlot[]): CohortPlot[][] {
  const origin = panels[0]?.coordinateKey;
  const plotted = panels
    .filter((panel) => panel.coordinateKey === origin)
    .slice(0, MAX_OVERLAY_METRICS);
  if (plotted.length === 0) return [];
  if (
    plotted.length === 2 &&
    plotted[0].series[0]?.descriptor?.unit_id === plotted[1].series[0]?.descriptor?.unit_id &&
    (formatUnitSymbol(plotted[0].unit) ?? '') === (formatUnitSymbol(plotted[1].unit) ?? '')
  ) {
    return [plotted];
  }
  return plotted.map((panel) => [panel]);
}

/**
 * The metrics Overlay draws, in panel order: the user's choice where it still names metrics
 * on one x axis, otherwise the first two on the first metric's x axis.
 */
export function overlayChosenPanels(
  panels: readonly CohortPlot[],
  chosenCodes: readonly string[] | null
): CohortPlot[] {
  const chosen = panels.filter((panel) => chosenCodes?.includes(panel.code));
  const kept = chosen
    .filter((panel) => panel.coordinateKey === chosen[0].coordinateKey)
    .slice(0, MAX_OVERLAY_METRICS);
  return kept.length > 0 ? kept : overlayAxisGroup(panels).flat();
}

export interface OverlayMetricChoice {
  panel: CohortPlot;
  chosen: boolean;
  /**
   * Why the toggle cannot change: the last chosen metric, the limit reached, or a metric on
   * another x axis. Null when it can.
   */
  locked: 'last' | 'limit' | 'axis' | null;
}

/** One toggle per metric in the Overlay picker. */
export function overlayMetricChoices(
  panels: readonly CohortPlot[],
  chosen: readonly CohortPlot[]
): OverlayMetricChoice[] {
  const axis = chosen[0]?.coordinateKey;
  return panels.map((panel) => {
    if (chosen.includes(panel)) {
      return { panel, chosen: true, locked: chosen.length === 1 ? 'last' : null };
    }
    if (panel.coordinateKey !== axis) return { panel, chosen: false, locked: 'axis' };
    return {
      panel,
      chosen: false,
      locked: chosen.length >= MAX_OVERLAY_METRICS ? 'limit' : null,
    };
  });
}

function nameList(names: readonly string[]): string {
  return names.length <= 1
    ? (names[0] ?? '')
    : `${names.slice(0, -1).join(', ')} or ${names[names.length - 1]}`;
}

/** The sentence under the picker naming each metric left out and why; null when none is. */
export function overlayPickerNote(choices: readonly OverlayMetricChoice[]): string | null {
  const labels = overlayChoiceLabels(choices);
  const limited = labels.filter((_, index) => choices[index].locked === 'limit');
  const axisLabel = choices.find((choice) => choice.chosen)?.panel.coordinateLabel;
  const sentences = [
    limited.length > 0 ? `Clear a metric to overlay ${nameList(limited)}.` : null,
    ...choices.flatMap((choice, index) =>
      choice.locked === 'axis'
        ? [
            `${labels[index]} is plotted against ${choice.panel.coordinateLabel}, not ${axisLabel}, so it stays in Grid view.`,
          ]
        : []
    ),
  ].filter((sentence) => sentence !== null);
  return sentences.length > 0 ? sentences.join(' ') : null;
}

/** Each toggle's label: the metric name, with its unit where split panels repeat a name. */
export function overlayChoiceLabels(choices: readonly OverlayMetricChoice[]): string[] {
  const metricOf = ({ panel }: OverlayMetricChoice) => panel.metricName ?? panel.name;
  return choices.map((choice) => {
    const { panel } = choice;
    const repeated = choices.some(
      (other) => other.panel !== panel && metricOf(other) === metricOf(choice)
    );
    const unit = formatUnitSymbol(panel.unit);
    return repeated && unit ? `${panel.name} (${unit})` : panel.name;
  });
}

/** The tooltip on a locked toggle. */
export function overlayLockedReason(choice: OverlayMetricChoice): string | null {
  if (choice.locked === 'last') return 'Overlay needs at least one metric.';
  if (choice.locked === 'limit') return `Overlay plots ${MAX_OVERLAY_METRICS} metrics at most.`;
  if (choice.locked === 'axis') return `Plotted against ${choice.panel.coordinateLabel}.`;
  return null;
}

function overlayEventSeries(
  input: CompareOverlayInput,
  xDomain: readonly [number, number],
  markers: readonly RunEventMarker[],
  axisOrigin: string | null
): EventAnnotationSeries | undefined {
  if (markers.length === 0) return undefined;
  const areas: MarkAreaDatum[] = overlayEventBands(input, xDomain)
    .filter((band) => band.to > band.from)
    .map((band) => [
      {
        name: band.label,
        xAxis: band.from,
        itemStyle: { color: withAlpha(input.theme.event, EVENT_BAND_ALPHA) },
      },
      { xAxis: band.to },
    ]);
  return eventAnnotationSeries({
    id: '__fermplot_compare_events__',
    markers,
    theme: input.theme,
    axisOrigin,
    markArea:
      areas.length > 0
        ? { silent: true, label: { show: false }, animation: CHART_ANIMATION, data: areas }
        : undefined,
  });
}

type OverlayEventInput = Pick<CompareOverlayInput, 'xMode' | 'eventBands' | 'xDomain'>;

// The overlay's x domain covers only its chosen metrics, so the clock-mode width test runs again here.
function overlayEventBands(
  input: OverlayEventInput,
  xDomain: readonly [number, number]
): readonly MetricPanelEventBand[] {
  return input.xMode === 'clock'
    ? bandsNarrowerThanHalf(input.eventBands, xDomain)
    : input.eventBands;
}

/** The events the overlay draws over these plots, which the hover card can name. */
export function overlayEventMarkers(
  input: OverlayEventInput,
  plotted: readonly CohortPlot[]
): RunEventMarker[] {
  if (!plotted.some((panel) => panel.canUseRunAnnotations)) return [];
  return overlayEventBands(input, cohortXDomain(plotted) ?? input.xDomain).map((band) => ({
    hours: band.from,
    label: band.label,
    ...(band.kind === undefined ? {} : { kind: band.kind }),
  }));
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
      label: { show: false },
      data: gapSpans.map((gap) => [
        {
          name: 'Data gap',
          xAxis: gap.from,
          itemStyle: { color: withAlpha(color, GAP_SPAN_ALPHA) },
        },
        { xAxis: gap.to },
      ]),
    },
  };
}

/**
 * Each axis covers its panels' union with headroom, on round steps; the second axis takes
 * as many steps as the first, so its ticks fall on the first axis's gridlines.
 */
function alignedAxisExtents(
  unions: readonly ([number, number] | null)[]
): (NiceAxisExtent | null)[] {
  const first = niceExtent(unions[0] ?? null, OVERLAY_Y_TICKS);
  return unions.map((union, index) => {
    if (index === 0) return first;
    return first
      ? alignedNiceExtent(union, axisTicks(first).length - 1)
      : niceExtent(union, OVERLAY_Y_TICKS);
  });
}

export function buildCompareOverlayOption(
  input: CompareOverlayInput
): CompareOverlayOption & { grid: { left: number; right: number } } {
  const { theme } = input;
  const axes = overlayAxisGroup(input.panels);
  const unions = axes.map((group) => {
    const domain = numericExtent(group.flatMap((panel) => panel.yDomain ?? []));
    return domain ? (expandedYDomain(domain, controlledYSpan(group)) ?? domain) : null;
  });
  const yExtents = alignedAxisExtents(unions);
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

  const layers = axes.flatMap((group, axisIndex) =>
    (yExtents[axisIndex] ? group : []).flatMap((panel) =>
      treatmentChartSeries(
        panel,
        theme,
        dimmed,
        axisIndex,
        overlayMetricDash(metricOrder.get(panel.code) ?? 0)
      )
    )
  );
  const series: LineSeriesOption[] = axes.flatMap((group, axisIndex) =>
    group
      .filter((panel) => !panel.offline)
      .flatMap((panel) =>
        panel.series.map((entry): LineSeriesOption => {
          const color = panelSlotColor(entry.slot, theme);
          const dash = overlayMetricDash(metricOrder.get(panel.code) ?? 0);
          const width = overlayRunLineWidth(entry.dash);
          return dimSeries(
            {
              ...baseSeries(),
              name: `${entry.seriesName} — ${panel.name}`,
              type: 'line',
              yAxisIndex: axisIndex,
              data: yExtents[axisIndex] ? entry.points.map(([hours, value]) => [hours, value]) : [],
              showSymbol: false,
              symbol: 'circle',
              symbolSize: LINE_SYMBOL_SIZE_PX,
              lineStyle: dash ? { width, type: dash } : { width },
              itemStyle: { color },
              emphasis: {
                scale: false,
                itemStyle: { color, borderColor: theme.card, borderWidth: 1.5 },
              },
              ...gapMarkArea(entry.gapSpans, color),
            },
            dimmed(entry.runId)
          );
        })
      )
  );

  // The overlay cannot mark quality on the curve itself, so without these it draws a
  // default read's `suspect` points as ordinary data (`docs/contracts/run-data.md`).
  const markers: ScatterSeriesOption[] = axes.flatMap((group, axisIndex) =>
    (yExtents[axisIndex] ? group : []).flatMap((panel) =>
      panel.series.flatMap((entry) => {
        const name = `${entry.seriesName} — ${panel.name}`;
        const color = panelSlotColor(entry.slot, theme);
        const points = panel.offline
          ? assaySeries({ ...entry, name }, theme)
          : [
              ...isolatedPointSeries(entry.points, { name, color }, entry.flaggedPoints),
              ...flaggedPointSeries(name, entry.flaggedPoints, color),
            ];
        return points.map((series) =>
          dimSeries({ ...series, yAxisIndex: axisIndex }, dimmed(entry.runId))
        );
      })
    )
  );

  const plotted = axes.flat();
  const xDomain = cohortXDomain(plotted) ?? input.xDomain;
  const eventMarkers = overlayEventMarkers(input, plotted);
  const clockAxis = input.xMode === 'clock' && input.clockOriginMs !== null;
  const axisOrigin =
    clockAxis || eventMarkers.length === 0 || cohortPanelAlignedToEvent(plotted[0])
      ? null
      : axisOriginLabel(axisOriginCandidates([], overlayEventBands(input, xDomain)));
  const events = overlayEventSeries(input, xDomain, eventMarkers, axisOrigin);
  const gutters = yExtents.map((extent) => tickGutterPx(extent, OVERLAY_GUTTER_PX, theme.mono));
  const xAxisFormatter = panelXAxisTickFormatter(input.xMode, input.clockOriginMs);

  return {
    animation: CHART_ANIMATION,
    grid: {
      left: gutters[0] ?? OVERLAY_GUTTER_PX,
      right: gutters[1] ?? OVERLAY_RIGHT_PX,
      top: OVERLAY_TOP_PX,
      bottom: OVERLAY_X_AXIS_BAND_PX,
      outerBoundsMode: 'none',
    },
    // No mouse trigger and no snapping: the overlay sets the crosshair's time itself, to an
    // event within reach or the nearest sample, so the crosshair and the hover card agree.
    tooltip: { trigger: 'axis', showContent: false, triggerOn: 'none' },
    dataZoom: [insideTimeZoom()],
    xAxis: {
      type: 'value',
      min: xDomain[0],
      max: xDomain[1],
      scale: false,
      splitNumber: 6,
      splitLine: { show: false },
      axisTick: { show: false },
      axisLine: { onZero: false, lineStyle: { color: theme.border } },
      name: axisOrigin
        ? hoursFromAxisName(axisOrigin)
        : panelXAxisName(input.xMode, input.clockOriginMs, cohortPanelXAxisName(plotted[0])),
      nameLocation: 'middle',
      nameGap: 22,
      nameMoveOverlap: false,
      nameTextStyle: { color: theme.axis, fontSize: AXIS_NAME_SIZE_PX },
      axisLabel: {
        ...labelStyle,
        hideOverlap: true,
        ...(!clockAxis && { showMinLabel: true, alignMinLabel: 'left' as const }),
        showMaxLabel: false,
        formatter: xAxisFormatter,
      },
      axisPointer: {
        show: true,
        type: 'line',
        snap: false,
        lineStyle: { color: theme.primary, width: 1, type: 'solid' },
        label: {
          show: true,
          backgroundColor: theme.primary,
          color: theme.primaryForeground,
          fontFamily: theme.mono,
          fontSize: LABEL_SIZE_PX,
          padding: [2, 4],
          formatter: ({ value }: { value: string | number | Date }) =>
            panelCursorLabel(Number(value), input.xMode, input.clockOriginMs),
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
        axisLine: { onZero: false, show: false },
        name: formatUnitSymbol(group[0].unit) ?? undefined,
        nameLocation: 'end' as const,
        nameGap: 8,
        nameTextStyle: {
          color: theme.axis,
          fontSize: AXIS_NAME_SIZE_PX,
          align: right ? ('left' as const) : ('right' as const),
          padding: right ? [0, 0, 0, AXIS_LABEL_MARGIN_PX] : [0, AXIS_LABEL_MARGIN_PX, 0, 0],
        },
        nameTruncate: { maxWidth: gutters[index] - AXIS_LABEL_MARGIN_PX },
        axisLabel: {
          ...labelStyle,
          showMinLabel: Boolean(extent),
          formatter: (value: number) => formatTickValue(value, extent?.interval),
          width: gutters[index] - AXIS_LABEL_MARGIN_PX,
          overflow: 'truncate' as const,
        },
        axisPointer: { show: false },
        ...(unions[index] && !extent ? unplottableAxis(theme.axis, right) : {}),
      };
    }),
    series: [...series, ...markers, ...layers, ...(events ? [events] : [])],
  };
}
