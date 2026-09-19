import { metricNameWithoutUnit } from '@/features/runs/lib/plottable-metrics';
import { acquisitionLabel } from '@/lib/series-identity';
import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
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
import { assaySeriesForSnapshot } from '@/features/runs/lib/run-panel-data';
import type { MetricPanelAssayPoint, YAxisScale } from './metric-panel-option';
import {
  baseLogAxis,
  baseValueAxis,
  CHART_ANIMATION,
  logSafeScatter,
  logSafeSeries,
} from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import { formatElapsedHours, formatMeasurement } from '@/lib/format-measurement';
import type { AxisId, PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataResponse, RunEventSummary } from '@/lib/validation/runs.schema';
import { runEventAnnotationSeries, runEventMarkers } from './run-event-markers';
import { axisLayout, axisTitle, drawnAxes, seriesColorFor } from './run-time-series-layout';
import {
  buildRunFlaggedScatterSeries,
  buildRunTimeSeriesSeries,
  isFlaggedScatterSeries,
  type RunChartSeries,
  runVariableSeriesName,
  type RunAssayOverlay,
} from './run-time-series-options';

/** Narrows series to the charts `run-time-series-chart.tsx` registers. */
export type RunTimeSeriesOption = ComposeOption<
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

// With `containLabel` the x-axis name's lowest pixel sits `band - 16` above the canvas bottom.
export const X_AXIS_BAND_PX = 26;

// ECharts pins the slider a fixed 44px above the canvas bottom (30 filler, 7 edge gap,
// 7 brush handle; `dataZoom/SliderZoomView.js`), so this is absolute px, not a share of
// the height: a '15%' band drew the axis name inside the slider at 300px tall.
const ZOOM_SLIDER_BAND_PX = 44;

export const BOTTOM_BAND_PX = X_AXIS_BAND_PX + ZOOM_SLIDER_BAND_PX;

// Canvas width, not viewport: deliberately not `useIsMobile`'s 768.
const NARROW_LEGEND_MAX_WIDTH_PX = 600;

const NARROW_LEGEND_LABEL_WIDTH_PX = 120;

/** The subset of ECharts' tooltip params this formatter reads; `value` is `[time, value]`. */
export interface RunTooltipEntry {
  axisValue?: unknown;
  marker?: unknown;
  seriesName?: string;
  value?: unknown;
}

const HTML_ESCAPES: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

// ECharts renders the formatter's return value as HTML, and series names are workspace data.
function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (character) => HTML_ESCAPES[character]);
}

function entryValue(entry: RunTooltipEntry): number | null {
  const raw = Array.isArray(entry.value) ? entry.value[1] : entry.value;
  return typeof raw === 'number' ? raw : null;
}

/** Raw values a log axis left out, by series name and then by elapsed hour. */
export type RunOmittedBySeriesName = ReadonlyMap<string, ReadonlyMap<number, number>>;

/** Axis tooltip: the elapsed time, then one row per series with its unit. */
export function formatRunTooltip(
  params: RunTooltipEntry | RunTooltipEntry[],
  unitBySeriesName: ReadonlyMap<string, string | null>,
  assaysBySeriesName: ReadonlyMap<string, readonly MetricPanelAssayPoint[]> = new Map(),
  omittedBySeriesName: RunOmittedBySeriesName = new Map()
): string {
  const entries = Array.isArray(params) ? params : [params];
  const axisValue = entries[0]?.axisValue;
  const header = escapeHtml(formatElapsedHours(typeof axisValue === 'number' ? axisValue : null));
  const rows = entries.map((entry) => {
    const marker = typeof entry.marker === 'string' ? entry.marker : '';
    const name = entry.seriesName ?? '';
    const unit = unitBySeriesName.get(name) ?? null;
    const value = entryValue(entry);
    const assay = assaysBySeriesName
      .get(name)
      ?.find(
        (point) =>
          Array.isArray(entry.value) && point.hours === entry.value[0] && point.value === value
      );
    const reported = assay?.reported;
    const provenance =
      reported && (reported.value !== value || reported.unit !== unit)
        ? ` (reported ${formatMeasurement(reported.value, reported.unit)})`
        : '';
    // A null the log axis made: the reading exists, so printing the no-value dash would
    // report a gap the record does not have.
    const omitted =
      value === null && Array.isArray(entry.value)
        ? omittedBySeriesName.get(name)?.get(Number(entry.value[0]))
        : undefined;
    const text =
      omitted === undefined
        ? formatMeasurement(value, unit)
        : `${formatMeasurement(omitted, unit)} · not drawn on log axis`;
    return `${marker}${escapeHtml(name)}: ${escapeHtml(text)}${escapeHtml(provenance)}`;
  });
  return [header, ...rows].join('<br/>');
}

export interface RunTimeSeriesOptionInput {
  theme: ChartTheme;
  /** Measured container width in px, or null before the ResizeObserver reports. */
  width: number | null;
  overlay?: RunAssayOverlay;
  events?: readonly RunEventSummary[];
  /** False for the export: drops both the slider and the band reserved for it. */
  drawsZoomSlider?: boolean;
  /** Keyed by the layout axis `id`; an axis this omits is linear (#803). */
  axisScales?: ReadonlyMap<AxisId, YAxisScale>;
}

interface LogAdjustedSeries {
  series: RunChartSeries[];
  omitted: Map<string, Map<number, number>>;
  drawnByAxisIndex: number[];
}

/**
 * Nonpositive points removed from every series on a log axis, and what was removed.
 * New arrays throughout: the series data is the stored reading.
 */
function applyLogScales(
  series: readonly RunChartSeries[],
  scaleByAxisIndex: readonly YAxisScale[]
): LogAdjustedSeries {
  const omitted = new Map<string, Map<number, number>>();
  const drawnByAxisIndex = scaleByAxisIndex.map(() => 0);
  const adjusted = series.map((entry) => {
    const axisIndex = entry.yAxisIndex;
    if (scaleByAxisIndex[axisIndex] !== 'log') return entry;
    if (entry.type === 'line') {
      const safe = logSafeSeries(entry.data);
      const dropped = omitted.get(entry.name) ?? new Map<number, number>();
      entry.data.forEach(([hours, value], index) => {
        if (value !== null && safe.points[index][1] === null) dropped.set(hours, value);
      });
      if (dropped.size > 0) omitted.set(entry.name, dropped);
      drawnByAxisIndex[axisIndex] += safe.points.filter(([, value]) => value !== null).length;
      return { ...entry, data: safe.points };
    }
    // Every scatter this module builds holds `[hours, value]` pairs.
    const safe = logSafeScatter(entry.data as [number, number][]);
    drawnByAxisIndex[axisIndex] += safe.points.length;
    return { ...entry, data: safe.points };
  });
  return { series: adjusted, omitted, drawnByAxisIndex };
}

/** Build the ECharts option for a run's time series. Pure: it never reads the DOM. */
export function buildRunTimeSeriesOption(
  data: RunDataResponse,
  layout: PlotLayout,
  { theme, width, overlay, events, drawsZoomSlider = true, axisScales }: RunTimeSeriesOptionInput
): RunTimeSeriesOption {
  const axisColor = theme.axis;
  const gridColor = theme.grid;

  // `yAxis` is mapped from this list and `placementOf` searches it; filtering only one
  // of them puts every series on the wrong axis.
  const visible: PlotLayout = { axes: drawnAxes(layout), hidden: layout.hidden };

  // Renumbered by drawn order: id 1 is the left-hand axis, and `hidden` can remove it.
  const placedIds = visible.axes.map((_, index) => (index + 1) as AxisId);
  const placement = axisLayout(width, placedIds);
  const displayNames = new Map(
    data.variables.map((variable) => [
      variable.series_id,
      `${metricNameWithoutUnit(variable.variable_display_name, variable.unit ?? null)} · ${acquisitionLabel(variable.descriptor)}`,
    ])
  );
  const colorByVariable = new Map(
    data.variables.map((variable, index) => [variable.series_id, seriesColorFor(index, theme)])
  );
  const unitBySeriesName = new Map(
    data.variables.map((variable) => [runVariableSeriesName(variable), variable.unit ?? null])
  );

  const assayGroups = overlay
    ? assaySeriesForSnapshot(overlay.results, overlay.samples).series
    : [];
  const assaysBySeriesName = new Map<string, readonly MetricPanelAssayPoint[]>();
  for (const [index, group] of assayGroups.entries()) {
    colorByVariable.set(group.key, seriesColorFor(data.variables.length + index, theme));
    displayNames.set(group.key, group.name);
    for (const suffix of ['', ' (suspect)', ' (invalidated)']) {
      const name = `${group.name}${suffix}`;
      unitBySeriesName.set(name, group.unit);
      assaysBySeriesName.set(name, group.points);
    }
  }

  const multiAxis = visible.axes.length > 1;

  const scaleByAxisIndex: YAxisScale[] = visible.axes.map(
    (axis) => axisScales?.get(axis.id) ?? 'linear'
  );

  const variableSeries = buildRunTimeSeriesSeries(data, theme, visible, overlay);
  // Not in `variableSeries`: the legend is built from that list, and a hollow marker set is
  // an annotation on a curve, not a curve the reader toggles.
  const flaggedSeries = buildRunFlaggedScatterSeries(data, theme, visible);
  const drawn = applyLogScales([...variableSeries, ...flaggedSeries], scaleByAxisIndex);
  const legendNames = variableSeries
    .filter((entry) => !isFlaggedScatterSeries(entry))
    .map((entry) => entry.name);
  // Own series: a markLine on `series[0]` vanishes when the legend hides that series.
  // Appended last so the rules draw over the curves.
  const eventSeries = runEventAnnotationSeries(runEventMarkers(data, events), theme);
  const series = [...drawn.series, ...(eventSeries ? [eventSeries] : [])];

  const yAxis = visible.axes.map((axis, index) => ({
    ...(scaleByAxisIndex[index] === 'log' ? baseLogAxis() : baseValueAxis()),
    // ECharts computes log(0) for an axis with nothing drawable, which renders NaN ticks.
    ...(scaleByAxisIndex[index] === 'log' && drawn.drawnByAxisIndex[index] === 0
      ? { min: 1, max: 10 }
      : {}),
    name: axisTitle(axis, displayNames),
    nameLocation: 'middle' as const,
    nameGap: Y_AXIS_NAME_GAP,
    position: placement.positions[placedIds[index]].position,
    offset: placement.positions[placedIds[index]].offset,
    axisLine: {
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
    tooltip: {
      trigger: 'axis',
      formatter: (params: unknown) =>
        formatRunTooltip(
          params as RunTooltipEntry | RunTooltipEntry[],
          unitBySeriesName,
          assaysBySeriesName,
          drawn.omitted
        ),
      textStyle: { color: theme.foreground },
      backgroundColor: theme.card,
      borderColor: theme.grid,
      borderWidth: 1,
    },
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
    // No saveAsImage: the data tab's Export menu replaces it (#466).
    toolbox: {
      top: 24,
      right: 0,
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
      top: 50,
      containLabel: true,
    },
    dataZoom: [
      { type: 'inside', start: 0, end: 100 },
      ...(drawsZoomSlider ? [{ type: 'slider' as const, start: 0, end: 100 }] : []),
    ],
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
    xAxis: {
      ...baseValueAxis(),
      name: 'Time (h)',
      nameLocation: 'middle',
      nameGap: 30,
      axisLine: { lineStyle: { color: axisColor } },
      splitLine: { lineStyle: { color: gridColor } },
      axisLabel: { color: axisColor },
      nameTextStyle: { color: axisColor },
    },
    yAxis,
    series,
  };
}
