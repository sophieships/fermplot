import type { EChartsCoreOption } from 'echarts/core';
import { baseSeries, baseValueAxis, CHART_ANIMATION } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import { formatElapsedHours, formatMeasurement } from '@/lib/format-measurement';
import { formatMetricLabel } from '@/lib/units';
import type {
  RunComparisonMetric,
  RunComparisonResponse,
  RunComparisonSeries,
} from '@/lib/validation/runs.schema';
import { runColor } from './run-color-slots';

export function metricLabel(metric: RunComparisonMetric): string {
  return formatMetricLabel(metric.variable_display_name, metric.units);
}

function seriesLabel(series: RunComparisonSeries, runNames: Map<string, string>): string {
  const runName = runNames.get(series.run_id) ?? series.run_id;
  return `${runName} - ${formatMetricLabel(series.variable_display_name, series.unit)}`;
}

function latestPoint(
  series: RunComparisonSeries,
  xField: RunComparisonResponse['alignment']['x_field']
) {
  const points =
    xField === 'ts_utc' ? series.points.filter((point) => point.ts_utc) : series.points;
  return points.at(-1);
}

export interface ComparisonSeriesTableRow {
  key: string;
  /** The run the row belongs to, which is what its colour slot is keyed by. */
  runId: string;
  runName: string;
  metricName: string;
  /** The unit symbol, or null when the series carries none. */
  unit: string | null;
  plottedPoints: number;
  rawPoints: number;
  latestValue: number | null | undefined;
  /** The latest value under the precision policy, with its unit (rule 3). */
  latestLabel: string;
  qualitySummary: string;
}

function summarizeQuality(series: RunComparisonSeries): string {
  const counts = new Map<string, number>();
  for (const point of series.points) {
    counts.set(point.quality, (counts.get(point.quality) ?? 0) + 1);
  }
  if (counts.size === 0) return '--';
  return [...counts.entries()]
    .sort(([qualityA], [qualityB]) => qualityA.localeCompare(qualityB))
    .map(([quality, count]) => `${quality} ${count}`)
    .join(', ');
}

export function comparisonSeriesTableRows(
  comparison: RunComparisonResponse,
  runNames: Map<string, string>
): ComparisonSeriesTableRow[] {
  return comparison.series.map((series) => {
    const plotted = plottedPoints(series, comparison.alignment.x_field);
    const latest = latestPoint(series, comparison.alignment.x_field);
    return {
      key: `${series.run_id}-${series.variable_name}`,
      runId: series.run_id,
      runName: runNames.get(series.run_id) ?? series.run_id,
      metricName: series.variable_display_name,
      unit: series.unit ?? null,
      plottedPoints: plotted.length,
      // Pre-decimation count when the server sends it: `point_count` is the
      // number of points in the response, so a "raw" column reading it could
      // never show how much decimation dropped (#563).
      rawPoints: series.original_point_count ?? series.point_count,
      latestValue: latest?.value,
      latestLabel: formatMeasurement(latest?.value, series.unit),
      qualitySummary: summarizeQuality(series),
    };
  });
}

function formatAxisTick(value: number | string): string {
  if (typeof value !== 'number') return String(value);
  const abs = Math.abs(value);
  if (abs >= 100 || (abs > 0 && abs < 0.01)) return value.toPrecision(3);
  return Number.isInteger(value)
    ? String(value)
    : value.toLocaleString(undefined, { maximumFractionDigits: 3 });
}

/**
 * Tick templates for the absolute-mode time axis, one per zoom level ECharts
 * picks between. #548: the numeric `formatAxisTick` used to run on this axis too
 * and turned every tick into `1.79e+12`. ECharts' own day-level default is the
 * bare day number, which reads as a number on an axis named `Timestamp (UTC)`,
 * so the month rides along with it.
 */
const TIME_AXIS_TICK_FORMAT = {
  year: '{yyyy}',
  month: '{MMM}',
  day: '{MMM} {d}',
  hour: '{HH}:{mm}',
  minute: '{HH}:{mm}',
  second: '{HH}:{mm}:{ss}',
  millisecond: '{HH}:{mm}:{ss} {SSS}',
  none: '{yyyy}-{MM}-{dd} {HH}:{mm}',
};

export function plottedPoints(
  series: RunComparisonSeries,
  xField: RunComparisonResponse['alignment']['x_field']
): Array<[string | number, number]> {
  return series.points
    .map((point) => {
      if (xField === 'ts_utc') {
        return point.ts_utc ? [point.ts_utc, point.value] : null;
      }
      return [point.time_hours, point.value];
    })
    .filter((point): point is [string | number, number] => point !== null);
}

export function comparisonPlottedPointCount(comparison: RunComparisonResponse): number {
  return comparison.series.reduce(
    (total, series) => total + plottedPoints(series, comparison.alignment.x_field).length,
    0
  );
}

export function shouldFallbackToRelativeAlignment(comparison: RunComparisonResponse): boolean {
  return (
    comparison.alignment.mode === 'absolute' &&
    comparison.alignment.x_field === 'ts_utc' &&
    comparisonPlottedPointCount(comparison) === 0 &&
    comparison.series.some((series) =>
      series.points.some((point) => Number.isFinite(point.time_hours))
    )
  );
}

export function comparisonMetricExtents(
  comparison: RunComparisonResponse
): Map<string, [number, number]> {
  const extents = new Map<string, [number, number]>();
  for (const series of comparison.series) {
    for (const [, value] of plottedPoints(series, comparison.alignment.x_field)) {
      const current = extents.get(series.variable_name);
      if (!current) {
        extents.set(series.variable_name, [value, value]);
      } else {
        current[0] = Math.min(current[0], value);
        current[1] = Math.max(current[1], value);
      }
    }
  }

  for (const [metric, [min, max]] of extents) {
    if (min === max) {
      const pad = Math.abs(min) > 0 ? Math.abs(min) * 0.1 : 1;
      extents.set(metric, [min - pad, max + pad]);
    }
  }
  return extents;
}

export interface SmallMultiplePanel {
  key: string;
  runId: string;
  runName: string;
  metricName: string;
  metricLabel: string;
  series: RunComparisonSeries[];
  yExtent: [number, number] | undefined;
}

/**
 * The fields this tooltip reads; ECharts hands over a superset. `value` is the
 * `[x, y]` pair the series was given -- x being either elapsed hours or a UTC
 * timestamp, depending on the alignment.
 */
export interface ComparisonTooltipEntry {
  axisValue?: unknown;
  axisValueLabel?: unknown;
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

/** A series is named after a run and a metric, both workspace data. */
function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (character) => HTML_ESCAPES[character]);
}

/**
 * Axis tooltip: the x the crosshair is on, then one row per series with its
 * unit (rule 3 of `lib/chart-rules.ts`).
 *
 * In absolute mode ECharts has already formatted the timestamp into
 * `axisValueLabel` under `useUTC`, and reformatting the raw epoch here would be
 * the local-zone bug #548 fixed on the axis.
 */
export function formatComparisonTooltip(
  params: ComparisonTooltipEntry | ComparisonTooltipEntry[],
  unitBySeriesName: ReadonlyMap<string, string | null>,
  isAbsolute: boolean
): string {
  const entries = Array.isArray(params) ? params : [params];
  const first = entries[0];
  const axisValue = first?.axisValue;
  const header =
    isAbsolute || typeof axisValue !== 'number'
      ? String(first?.axisValueLabel ?? '')
      : formatElapsedHours(axisValue);
  const rows = entries.map((entry) => {
    const marker = typeof entry.marker === 'string' ? entry.marker : '';
    const name = entry.seriesName ?? '';
    const raw = Array.isArray(entry.value) ? entry.value[1] : entry.value;
    const value = typeof raw === 'number' ? raw : null;
    return `${marker}${escapeHtml(name)}: ${escapeHtml(
      formatMeasurement(value, unitBySeriesName.get(name) ?? null)
    )}`;
  });
  return [escapeHtml(header), ...rows].join('<br/>');
}

export interface ComparisonChartOptions {
  seriesFilter?: (series: RunComparisonSeries) => boolean;
  yExtent?: [number, number];
  showLegend?: boolean;
  dataZoomMode?: 'slider' | 'inside' | 'none';
  compact?: boolean;
  /**
   * Which colour slot each run holds, from the view's selection state. A run
   * missing from the map falls to the first slot.
   */
  runSlots?: ReadonlyMap<string, number>;
}

export function buildComparisonChartOption(
  comparison: RunComparisonResponse,
  theme: ChartTheme,
  options: ComparisonChartOptions = {}
): EChartsCoreOption {
  const axisColor = theme.axis;
  const gridColor = theme.grid;
  const runSlots = options.runSlots ?? new Map<string, number>();
  const runNames = new Map(comparison.runs.map((run) => [run.id, run.name]));
  // Keyed by the name the series is drawn under, which is what a tooltip entry
  // carries back.
  const unitBySeriesName = new Map(
    comparison.series.map((entry) => [seriesLabel(entry, runNames), entry.unit ?? null])
  );
  const isAbsolute = comparison.alignment.x_field === 'ts_utc';
  const showLegend = options.showLegend ?? true;
  const dataZoomMode = options.dataZoomMode ?? 'slider';
  const series = options.seriesFilter
    ? comparison.series.filter(options.seriesFilter)
    : comparison.series;
  const dataZoom =
    dataZoomMode === 'none'
      ? []
      : [
          {
            type: 'inside',
            xAxisIndex: 0,
            yAxisIndex: 'none',
            start: 0,
            end: 100,
          },
          ...(dataZoomMode === 'slider'
            ? [
                {
                  type: 'slider',
                  xAxisIndex: 0,
                  yAxisIndex: 'none',
                  start: 0,
                  end: 100,
                },
              ]
            : []),
        ];

  return {
    // Absolute mode plots `ts_utc`, and every label ECharts derives from that
    // axis -- ticks, tooltip header, axis-pointer label -- otherwise renders in
    // the viewer's local zone while the axis name promises UTC (#548).
    useUTC: true,
    animation: CHART_ANIMATION,
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      formatter: (params: unknown) =>
        formatComparisonTooltip(
          params as ComparisonTooltipEntry | ComparisonTooltipEntry[],
          unitBySeriesName,
          isAbsolute
        ),
      textStyle: { color: theme.foreground },
      backgroundColor: theme.card,
      borderColor: theme.grid,
      borderWidth: 1,
      axisPointer: { type: 'cross' },
    },
    axisPointer: {
      link: [{ xAxisIndex: 'all' }],
      label: { color: theme.card, backgroundColor: theme.axis },
    },
    legend: {
      type: 'scroll',
      top: 0,
      textStyle: { color: theme.foreground },
      tooltip: {
        show: true,
        confine: true,
        extraCssText: 'max-width: 320px; white-space: normal; overflow-wrap: anywhere;',
      },
      show: showLegend,
    },
    grid: {
      left: options.compact ? 44 : '3%',
      right: options.compact ? 16 : '4%',
      bottom: dataZoomMode === 'slider' ? '16%' : 42,
      top: showLegend ? 48 : 16,
      containLabel: true,
    },
    dataZoom,
    xAxis: {
      ...baseValueAxis(),
      type: isAbsolute ? 'time' : 'value',
      name: isAbsolute ? 'Timestamp (UTC)' : 'Time (h)',
      nameLocation: 'middle',
      nameGap: 32,
      axisLine: { lineStyle: { color: axisColor } },
      splitLine: { lineStyle: { color: gridColor } },
      axisLabel: {
        color: axisColor,
        formatter: isAbsolute ? TIME_AXIS_TICK_FORMAT : formatAxisTick,
      },
      nameTextStyle: { color: axisColor },
    },
    yAxis: {
      ...baseValueAxis(),
      min: options.yExtent?.[0],
      max: options.yExtent?.[1],
      axisLine: { lineStyle: { color: axisColor } },
      splitLine: { lineStyle: { color: gridColor } },
      axisLabel: { color: axisColor, formatter: formatAxisTick },
    },
    series: series.map((series) => {
      const data = plottedPoints(series, comparison.alignment.x_field);

      // Coloured by the run's slot, not by position in this filtered array:
      // that is what keeps one run the same colour in the overlay, in its small
      // multiple, in the legend and in the table.
      return {
        ...baseSeries(),
        name: seriesLabel(series, runNames),
        type: 'line',
        data,
        lineStyle: { width: options.compact ? 2 : 2.5 },
        showSymbol: data.length <= 1,
        itemStyle: { color: runColor(theme, runSlots, series.run_id) },
        emphasis: { focus: 'series' },
      };
    }),
    // No colour in either unit: a media unit is merged when its query starts
    // matching and is not re-applied by a later setOption, so a colour set here
    // survives a theme toggle that rebuilt everything else. It belongs on the
    // legend itself.
    media: [
      {
        query: { maxWidth: 600 },
        option: {
          legend: {
            left: 8,
            right: 8,
            itemWidth: 18,
            itemGap: 10,
            pageIconSize: 10,
            pageButtonGap: 6,
            textStyle: {
              width: 120,
              overflow: 'truncate',
              ellipsis: '…',
            },
          },
        },
      },
      {
        query: { minWidth: 601 },
        option: {
          legend: {
            left: 8,
            right: 8,
            itemWidth: 25,
            itemGap: 10,
            pageIconSize: 15,
            pageButtonGap: 6,
            textStyle: {
              width: 260,
              overflow: 'truncate',
              ellipsis: '…',
            },
          },
        },
      },
    ],
  };
}

export function buildSmallMultipleChartOption(
  comparison: RunComparisonResponse,
  theme: ChartTheme,
  panel: Pick<SmallMultiplePanel, 'runId' | 'metricName' | 'yExtent'>,
  runSlots?: ReadonlyMap<string, number>
): EChartsCoreOption {
  return buildComparisonChartOption(comparison, theme, {
    seriesFilter: (series) =>
      series.run_id === panel.runId && series.variable_name === panel.metricName,
    yExtent: panel.yExtent,
    showLegend: false,
    dataZoomMode: 'inside',
    compact: true,
    runSlots,
  });
}
