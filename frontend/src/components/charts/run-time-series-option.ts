import type { CustomSeriesOption, LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import type {
  DataZoomComponentOption,
  GridComponentOption,
  LegendComponentOption,
  MarkAreaComponentOption,
  MarkLineComponentOption,
  ToolboxComponentOption,
  TooltipComponentOption,
} from 'echarts/components';
import type { ComposeOption } from 'echarts/core';
import type { KindedRunEventSummary, RunDataResponse } from '@/lib/api/endpoints/runs';
import { assaySeriesForSnapshot } from '@/lib/assay-overlay';
import {
  baseLogAxis,
  baseValueAxis,
  CHART_ANIMATION,
  isLogDrawable,
  logSafeSeries,
} from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import { escapeHtml } from '@/lib/escape-html';
import { formatElapsedHours, formatMeasurement } from '@/lib/format-measurement';
import { niceExtent } from '@/lib/numeric-extent';
import type { AxisId, PlotLayout } from '@/lib/validation/plot-layout.schema';
import { controlledYSpan, expandedYDomain } from './controlled-y-span';
import { axisOriginLabel, hoursFromAxisName } from './event-label-placement';
import {
  CENSORED_MARKER_SYMBOLS,
  FLAGGED_MARKER_SYMBOLS,
  flaggedMarkerSeriesId,
} from './flagged-markers';
import { insideTimeZoom, type MetricPanelAssayPoint, type YAxisScale } from './metric-panel-option';
import { EVENT_LABEL_STRIP_PX } from './panel-style';
import { eventAnnotationSeries, RUN_EVENT_SERIES_ID, runEventMarkers } from './run-event-markers';
import { axisLayout, axisTitle, drawnAxes } from './run-time-series-layout';
import {
  buildRunFlaggedScatterSeries,
  buildRunIsolatedScatterSeries,
  buildRunTimeSeriesSeries,
  isFlaggedScatterSeries,
  type RunAssayOverlay,
  type RunChartSeries,
  runChartNames,
  runSeriesColors,
} from './run-time-series-options';

/** Narrows series to the charts `run-time-series-chart.tsx` registers. */
export type RunTimeSeriesOption = ComposeOption<
  | CustomSeriesOption
  | DataZoomComponentOption
  | GridComponentOption
  | LegendComponentOption
  | LineSeriesOption
  | MarkAreaComponentOption
  | MarkLineComponentOption
  | ScatterSeriesOption
  | ToolboxComponentOption
  | TooltipComponentOption
>;

// Must clear the widest tick label; `AXIS_NAME_ROOM_PX` is sized to hold this plus the glyphs.
const Y_AXIS_NAME_GAP = 45;

// The grid holds its tick labels, so the x-axis name's lowest pixel sits `band - 16` above the
// canvas bottom.
const X_AXIS_BAND_PX = 26;

// ECharts pins the slider a fixed 44px above the canvas bottom (30 filler, the 7px
// `defaultLocationEdgeGap` it is given, 7 brush handle; `dataZoom/SliderZoomView.js`), so this
// is absolute px, not a share of the height: a '15%' band drew the axis name inside the slider
// at 300px tall.
const ZOOM_SLIDER_BAND_PX = 44;

const BOTTOM_BAND_PX = X_AXIS_BAND_PX + ZOOM_SLIDER_BAND_PX;

// The toolbox icons end here, with the padding and item gap it is given; event labels go in a
// strip below them.
const TOOLBOX_BOTTOM_PX = 42;

// Canvas width, not viewport: deliberately not `useIsMobile`'s 768.
const NARROW_LEGEND_MAX_WIDTH_PX = 600;

const NARROW_LEGEND_LABEL_WIDTH_PX = 120;

/** The subset of ECharts' tooltip params this formatter reads; `value` is `[time, value]`. */
export interface RunTooltipEntry {
  axisValue?: unknown;
  marker?: unknown;
  seriesId?: string;
  seriesName?: string;
  value?: unknown;
  /** The point's index in its series' data. */
  dataIndex?: number;
}

function entryValue(entry: RunTooltipEntry): number | null {
  const raw = Array.isArray(entry.value) ? entry.value[1] : entry.value;
  return typeof raw === 'number' ? raw : null;
}

// ECharts reports the same null for a line break, an omitted log reading and a missing value.
type OmittedPoint = number | 'placeholder';

/** Axis tooltip: the elapsed time, then one row per reading with its unit. */
export function formatRunTooltip(
  params: RunTooltipEntry | RunTooltipEntry[],
  unitBySeriesId: ReadonlyMap<string, string | null>,
  assaysBySeriesId: ReadonlyMap<string, readonly MetricPanelAssayPoint[]> = new Map(),
  omittedBySeriesId: ReadonlyMap<string, ReadonlyMap<number, OmittedPoint>> = new Map()
): string {
  const entries = Array.isArray(params) ? params : [params];
  const axisValue = entries[0]?.axisValue;
  const header = escapeHtml(formatElapsedHours(typeof axisValue === 'number' ? axisValue : null));
  const rows = entries.flatMap((entry) => {
    const marker = typeof entry.marker === 'string' ? entry.marker : '';
    const name = entry.seriesName ?? '';
    const id = entry.seriesId ?? '';
    const unit = unitBySeriesId.get(id) ?? null;
    const value = entryValue(entry);
    const omitted =
      value === null && entry.dataIndex !== undefined
        ? omittedBySeriesId.get(id)?.get(entry.dataIndex)
        : undefined;
    if (omitted === 'placeholder') return [];
    const assay =
      entry.dataIndex === undefined ? undefined : assaysBySeriesId.get(id)?.[entry.dataIndex];
    const reported = assay?.reported;
    const censoring = assay?.censoring;
    const sample = assay?.observation ? ` · ${assay.observation}` : '';
    const provenance =
      reported && (reported.value !== value || reported.unit !== unit)
        ? ` (reported ${formatMeasurement(reported.value, reported.unit, censoring)})`
        : '';
    const text =
      omitted === undefined
        ? formatMeasurement(value, unit, censoring)
        : `${formatMeasurement(omitted, unit, censoring)} · not drawn on log axis`;
    return `${marker}${escapeHtml(name + sample)}: ${escapeHtml(text)}${escapeHtml(provenance)}`;
  });
  return [header, ...rows].join('<br/>');
}

export interface RunTimeSeriesOptionInput {
  theme: ChartTheme;
  /** Measured container width in px, or null before the ResizeObserver reports. */
  width: number | null;
  overlay?: RunAssayOverlay;
  events?: readonly KindedRunEventSummary[];
  /** False for the export: drops both the slider and the band reserved for it. */
  drawsZoomSlider?: boolean;
  /** Keyed by the layout axis `id`; an axis this omits is linear (#803). */
  axisScales?: ReadonlyMap<AxisId, YAxisScale>;
  /** False when the caller names the series itself, as the run Overlay's header does. */
  showLegend?: boolean;
  /** Fixed x bounds, so the chart ends at the same hour as the panels beside it. */
  xDomain?: readonly [number, number];
  visibleWindow?: readonly [number, number];
  /** Colour slot by series id or assay group key, from `seriesColorSlots`. */
  seriesSlots?: ReadonlyMap<string, number>;
}

interface LogAdjustedSeries {
  series: RunChartSeries[];
  omitted: Map<string, Map<number, OmittedPoint>>;
  /** For a scatter that lost points, the stored index of each point it still draws. */
  keptBySeriesId: Map<string, number[]>;
  drawnByAxisIndex: number[];
}

/**
 * Track line breaks on both scales and remove nonpositive points on log axes.
 * New arrays throughout: the series data is the stored reading.
 */
function applyLogScales(
  series: readonly RunChartSeries[],
  scaleByAxisIndex: readonly YAxisScale[]
): LogAdjustedSeries {
  const omitted = new Map<string, Map<number, OmittedPoint>>();
  const keptBySeriesId = new Map<string, number[]>();
  const drawnByAxisIndex = scaleByAxisIndex.map(() => 0);
  const adjusted = series.map((entry) => {
    const axisIndex = entry.yAxisIndex;
    const log = scaleByAxisIndex[axisIndex] === 'log';
    if (entry.type === 'line') {
      if (!log && entry.placeholderIndices.length === 0) return entry;
      const dropped = new Map<number, OmittedPoint>();
      for (const index of entry.placeholderIndices) dropped.set(index, 'placeholder');
      omitted.set(entry.id, dropped);
      if (!log) return entry;
      const safe = logSafeSeries(entry.data);
      entry.data.forEach(([, value], index) => {
        if (value !== null && safe.points[index][1] === null) dropped.set(index, value);
      });
      drawnByAxisIndex[axisIndex] += safe.points.filter(([, value]) => value !== null).length;
      return { ...entry, data: safe.points };
    }
    if (!log) return entry;
    // Every scatter this module builds holds `[hours, value]` pairs.
    const data = entry.data as [number, number][];
    const kept = data.flatMap(([, value], index) => (isLogDrawable(value) ? [index] : []));
    if (kept.length < data.length) keptBySeriesId.set(entry.id, kept);
    drawnByAxisIndex[axisIndex] += kept.length;
    return { ...entry, data: kept.map((index) => data[index]) };
  });
  return { series: adjusted, omitted, keptBySeriesId, drawnByAxisIndex };
}

function legendOption(
  legendNames: string[],
  theme: ChartTheme
): Pick<RunTimeSeriesOption, 'legend' | 'media'> {
  return {
    legend: {
      type: 'scroll',
      left: 0,
      right: 0,
      top: 0,
      textStyle: { color: theme.foreground },
      // Explicit so the event annotation series gets no legend entry; `selected` is untouched.
      // The overlay's flagged assay markers are annotations too, and are filtered out here.
      data: legendNames,
    },
    // ECharts merges a matching media unit and never unmerges it (`model/Global.js`), so:
    // no colour in either unit (it would outlive a theme toggle), and the query-less
    // default must restate every key the narrow unit sets. A test pins the key sets.
    media: [
      {
        query: { maxWidth: NARROW_LEGEND_MAX_WIDTH_PX },
        option: {
          legend: {
            itemWidth: 18,
            pageIconSize: 10,
            textStyle: {
              width: NARROW_LEGEND_LABEL_WIDTH_PX,
              overflow: 'truncate',
              ellipsis: '…',
            },
            tooltip: { show: true, confine: true },
          },
        },
      },
      {
        option: {
          legend: {
            // ECharts' defaults, restated to undo the narrow unit; zrender's merge assigns
            // `width: undefined` like any other own key.
            itemWidth: 25,
            pageIconSize: 15,
            textStyle: {
              width: undefined,
              overflow: 'none',
              ellipsis: '…',
            },
            tooltip: { show: false, confine: false },
          },
        },
      },
    ],
  };
}

/** Build the ECharts option for a run's time series. Pure: it never reads the DOM. */
export function buildRunTimeSeriesOption(
  data: RunDataResponse,
  layout: PlotLayout,
  {
    theme,
    width,
    overlay,
    events,
    drawsZoomSlider = true,
    axisScales,
    showLegend = true,
    xDomain,
    visibleWindow,
    seriesSlots,
  }: RunTimeSeriesOptionInput
): RunTimeSeriesOption {
  const axisColor = theme.axis;
  const gridColor = theme.grid;

  // `yAxis` is mapped from this list and `placementOf` searches it; filtering only one
  // of them puts every series on the wrong axis.
  const visible: PlotLayout = { axes: drawnAxes(layout), hidden: layout.hidden };

  // Renumbered by drawn order: id 1 is the left-hand axis, and `hidden` can remove it.
  const placedIds = visible.axes.map((_, index) => (index + 1) as AxisId);
  const placement = axisLayout(width, placedIds);
  const displayNames = runChartNames(data, overlay).axis;
  const colorByVariable = runSeriesColors(data, theme, overlay, seriesSlots);
  const unitBySeriesId = new Map(
    data.variables.map((variable) => [variable.series_id, variable.unit ?? null])
  );

  const assayGroups = overlay
    ? assaySeriesForSnapshot(overlay.results, overlay.samples).series
    : [];
  // Each drawn series' points in its data order, so a tooltip entry's `dataIndex` names its
  // observation even when two points of one marker group share a time and value.
  const assaysBySeriesId = new Map<string, readonly MetricPanelAssayPoint[]>();
  for (const group of assayGroups) {
    const measured = group.points.filter((point) => !point.censoring);
    const drawn: [string, MetricPanelAssayPoint[]][] = [
      [group.key, measured.filter((point) => point.quality === 'good')],
      ...FLAGGED_MARKER_SYMBOLS.map(({ quality, label }): [string, MetricPanelAssayPoint[]] => [
        flaggedMarkerSeriesId(group.key, label),
        measured.filter((point) => point.quality === quality),
      ]),
      ...CENSORED_MARKER_SYMBOLS.map(({ censoring, label }): [string, MetricPanelAssayPoint[]] => [
        flaggedMarkerSeriesId(group.key, label),
        group.points.filter((point) => point.censoring === censoring),
      ]),
    ];
    for (const [id, points] of drawn) {
      unitBySeriesId.set(id, group.unit);
      assaysBySeriesId.set(id, points);
    }
  }

  const multiAxis = visible.axes.length > 1;

  const scaleByAxisIndex: YAxisScale[] = visible.axes.map(
    (axis) => axisScales?.get(axis.id) ?? 'linear'
  );

  const variableSeries = buildRunTimeSeriesSeries(data, theme, visible, overlay, seriesSlots);
  // Not in `variableSeries`: the legend is built from that list, and a hollow marker set is
  // an annotation on a curve, not a curve the reader toggles.
  const flaggedSeries = buildRunFlaggedScatterSeries(data, theme, visible, overlay, seriesSlots);
  const drawn = applyLogScales([...variableSeries, ...flaggedSeries], scaleByAxisIndex);
  const drawnAssaysBySeriesId = new Map(assaysBySeriesId);
  for (const [id, kept] of drawn.keptBySeriesId) {
    const points = assaysBySeriesId.get(id);
    if (points) {
      drawnAssaysBySeriesId.set(
        id,
        kept.map((index) => points[index])
      );
    }
  }
  const legendNames = variableSeries
    .filter((entry) => !isFlaggedScatterSeries(entry))
    .map((entry) => entry.name);
  // Own series: a markLine on `series[0]` vanishes when the legend hides that series.
  // Appended last so the rules draw over the curves.
  const markers = runEventMarkers(data, events);
  const axisOrigin = axisOriginLabel(markers);
  const eventSeries = eventAnnotationSeries({
    id: RUN_EVENT_SERIES_ID,
    markers,
    theme,
    axisOrigin,
  });
  const isolated = buildRunIsolatedScatterSeries(data, drawn.series);
  const series = [...drawn.series, ...isolated, ...(eventSeries ? [eventSeries] : [])];

  function linearBounds(index: number) {
    const axis = visible.axes[index];
    const span = controlledYSpan(
      axis.variables.map((id) => ({
        name: displayNames.get(id) ?? id,
        unit: axis.unit,
        series: variableSeries.flatMap((entry) =>
          entry.id === id && !isFlaggedScatterSeries(entry) ? [{ points: entry.data }] : []
        ),
      })),
      xDomain
    );
    if (!span.span) return {};
    // ECharts prints fixed endpoints verbatim. Round them outward at its default five splits.
    const bound =
      (side: 'min' | 'max') =>
      ({ min, max }: { min: number; max: number }) => {
        const expanded = expandedYDomain([min, max], span);
        return expanded && niceExtent(expanded, 5)?.[side];
      };
    return { min: bound('min'), max: bound('max') };
  }

  const yAxis = visible.axes.map((axis, index) => ({
    ...(scaleByAxisIndex[index] === 'log' ? baseLogAxis() : baseValueAxis()),
    // ECharts computes log(0) for an axis with nothing drawable, which renders NaN ticks.
    ...(scaleByAxisIndex[index] !== 'log'
      ? linearBounds(index)
      : drawn.drawnByAxisIndex[index] === 0
        ? { min: 1, max: 10 }
        : {}),
    name: axisTitle(axis, displayNames),
    nameLocation: 'middle' as const,
    nameGap: Y_AXIS_NAME_GAP,
    position: placement.positions[placedIds[index]].position,
    offset: placement.positions[placedIds[index]].offset,
    axisLine: {
      onZero: false,
      lineStyle: {
        color: multiAxis ? (colorByVariable.get(axis.variables[0]) ?? axisColor) : axisColor,
      },
    },
    splitLine: { show: index === 0, lineStyle: { color: gridColor } },
    axisLabel: { color: axisColor },
    nameTextStyle: { color: axisColor },
  }));

  return {
    animation: CHART_ANIMATION,
    backgroundColor: 'transparent',
    ...(showLegend ? legendOption(legendNames, theme) : {}),
    tooltip: {
      trigger: 'axis',
      formatter: (params: unknown) =>
        formatRunTooltip(
          params as RunTooltipEntry | RunTooltipEntry[],
          unitBySeriesId,
          drawnAssaysBySeriesId,
          drawn.omitted
        ),
      textStyle: { color: theme.foreground },
      backgroundColor: theme.card,
      borderColor: theme.grid,
      borderWidth: 1,
    },
    // No saveAsImage: the data tab's Export menu replaces it (#466).
    toolbox: {
      top: 24,
      right: 0,
      padding: 5,
      itemGap: 8,
      feature: {
        dataZoom: { yAxisIndex: 'none' },
        restore: {},
      },
      iconStyle: { borderColor: axisColor },
    },
    // `placement.gridLeft` for a single axis too: a '3%' margin clips its name below ~800px.
    grid: {
      left: placement.gridLeft,
      right: placement.gridRight,
      bottom: drawsZoomSlider ? BOTTOM_BAND_PX : X_AXIS_BAND_PX,
      top: eventSeries ? TOOLBOX_BOTTOM_PX + EVENT_LABEL_STRIP_PX : 50,
      outerBoundsMode: 'same',
      outerBoundsContain: 'axisLabel',
    },
    dataZoom: [
      insideTimeZoom(visibleWindow),
      ...(drawsZoomSlider
        ? [
            {
              type: 'slider' as const,
              ...(visibleWindow
                ? { startValue: visibleWindow[0], endValue: visibleWindow[1] }
                : { start: 0, end: 100 }),
              // The slider's end label sits right of the plot; with no right axis the margin
              // cannot hold it, and the x axis already shows the window while dragging.
              showDetail: multiAxis,
              defaultLocationEdgeGap: 7,
            },
          ]
        : []),
    ],
    xAxis: {
      ...baseValueAxis(),
      ...(xDomain ? { min: xDomain[0], max: xDomain[1], scale: false } : {}),
      name: axisOrigin ? hoursFromAxisName(axisOrigin) : 'Time (h)',
      nameLocation: 'middle',
      nameGap: 30,
      axisLine: { onZero: false, lineStyle: { color: axisColor } },
      splitLine: { lineStyle: { color: gridColor } },
      // A centred fractional endpoint (`48.123455`) is wider than the 16 px margin a left-only
      // chart has.
      axisLabel: { color: axisColor, alignMaxLabel: 'right' as const },
      nameTextStyle: { color: axisColor },
    },
    yAxis,
    series,
  };
}
