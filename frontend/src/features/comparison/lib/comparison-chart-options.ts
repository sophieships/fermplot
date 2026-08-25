import type { EChartsCoreOption } from 'echarts/core';
import { formatMetricLabel } from '@/lib/units';
import type {
  RunComparisonMetric,
  RunComparisonResponse,
  RunComparisonSeries,
} from '@/lib/validation/runs.schema';

const SERIES_COLORS = [
  '#2563eb',
  '#16a34a',
  '#f97316',
  '#9333ea',
  '#db2777',
  '#0891b2',
  '#65a30d',
  '#dc2626',
  '#4f46e5',
  '#0f766e',
];

const SERIES_COLORS_DARK = [
  '#60a5fa',
  '#4ade80',
  '#fb923c',
  '#c084fc',
  '#f472b6',
  '#22d3ee',
  '#a3e635',
  '#f87171',
  '#818cf8',
  '#2dd4bf',
];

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
  runName: string;
  metricName: string;
  unit: string;
  plottedPoints: number;
  rawPoints: number;
  latestValue: number | null | undefined;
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
      runName: runNames.get(series.run_id) ?? series.run_id,
      metricName: series.variable_display_name,
      unit: series.unit ?? '--',
      plottedPoints: plotted.length,
      // Pre-decimation count when the server sends it: `point_count` is the
      // number of points in the response, so a "raw" column reading it could
      // never show how much decimation dropped (#563).
      rawPoints: series.original_point_count ?? series.point_count,
      latestValue: latest?.value,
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

export function buildComparisonChartOption(
  comparison: RunComparisonResponse,
  isDark: boolean,
  options: {
    seriesFilter?: (series: RunComparisonSeries) => boolean;
    yExtent?: [number, number];
    showLegend?: boolean;
    dataZoomMode?: 'slider' | 'inside' | 'none';
    compact?: boolean;
  } = {}
): EChartsCoreOption {
  const colors = isDark ? SERIES_COLORS_DARK : SERIES_COLORS;
  const axisColor = isDark ? '#e5e7eb' : '#333333';
  const gridColor = isDark ? '#27272a' : '#e5e7eb';
  const runNames = new Map(comparison.runs.map((run) => [run.id, run.name]));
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
    backgroundColor: 'transparent',
    color: colors,
    tooltip: {
      trigger: 'axis',
      textStyle: { color: axisColor },
      backgroundColor: isDark ? '#23272e' : '#ffffff',
      borderColor: isDark ? '#52525b' : '#d1d5db',
      borderWidth: 1,
      axisPointer: { type: 'cross' },
    },
    axisPointer: {
      link: [{ xAxisIndex: 'all' }],
      label: { color: axisColor, backgroundColor: isDark ? '#3f3f46' : '#f4f4f5' },
    },
    legend: {
      type: 'scroll',
      top: 0,
      textStyle: { color: axisColor },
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
      type: 'value',
      min: options.yExtent?.[0],
      max: options.yExtent?.[1],
      axisLine: { lineStyle: { color: axisColor } },
      splitLine: { lineStyle: { color: gridColor } },
      axisLabel: { color: axisColor, formatter: formatAxisTick },
    },
    series: series.map((series, index) => {
      const data = plottedPoints(series, comparison.alignment.x_field);

      return {
        name: seriesLabel(series, runNames),
        type: 'line',
        data,
        smooth: false,
        lineStyle: { width: options.compact ? 2 : 2.5 },
        showSymbol: data.length <= 1,
        connectNulls: false,
        itemStyle: { color: colors[index % colors.length] },
        emphasis: { focus: 'series' },
      };
    }),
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
              color: axisColor,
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
              color: axisColor,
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
  isDark: boolean,
  panel: Pick<SmallMultiplePanel, 'runId' | 'metricName' | 'yExtent'>
): EChartsCoreOption {
  return buildComparisonChartOption(comparison, isDark, {
    seriesFilter: (series) =>
      series.run_id === panel.runId && series.variable_name === panel.metricName,
    yExtent: panel.yExtent,
    showLegend: false,
    dataZoomMode: 'inside',
    compact: true,
  });
}
