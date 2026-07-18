'use client';

import {
  IconArrowsJoin,
  IconChartLine,
  IconClock,
  IconLayoutGrid,
  IconRefresh,
  IconX,
} from '@tabler/icons-react';
import { LineChart } from 'echarts/charts';
import {
  AxisPointerComponent,
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useTheme } from 'next-themes';
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { FixedSizeList, type ListChildComponentProps } from 'react-window';
import { useDebounce } from 'use-debounce';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Toggle } from '@/components/ui/toggle';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { isAPIError } from '@/lib/api/errors';
import { logError } from '@/lib/error-utils';
import type {
  RunComparisonMetric,
  RunComparisonResponse,
  RunComparisonSeries,
  RunSummary,
} from '@/lib/validation/runs.schema';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { useComparisonParams } from './hooks/use-comparison-params';

echarts.use([
  AxisPointerComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DataZoomComponent,
  LineChart,
  CanvasRenderer,
]);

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

const GRID_PANEL_HEIGHT = 320;
const GRID_ROW_GAP = 16;
const RUN_SELECTOR_PAGE_SIZE = 50;
const RELATIVE_ALIGNMENT_FALLBACK_NOTICE =
  'Absolute time had no plottable timestamps, so this view switched to relative time.';

type ComparisonChartInstance = echarts.EChartsType & { group?: string };
type ComparisonLoadResult = {
  available: RunComparisonMetric[];
  comparison: RunComparisonResponse;
};

type FallbackComparisonCache = {
  key: string;
  result: ComparisonLoadResult;
};

function RunSelectorRow({
  run,
  isSelected,
  onToggle,
  disabled,
}: {
  run: RunSummary;
  isSelected: boolean;
  onToggle: (id: string) => void;
  disabled: boolean;
}) {
  return (
    <label
      data-testid="run-selector-row"
      className="flex min-w-0 cursor-pointer items-center gap-2 rounded-md px-3 py-2 hover:bg-muted/50 has-disabled:cursor-not-allowed has-disabled:opacity-50"
    >
      <input
        type="checkbox"
        checked={isSelected}
        disabled={disabled}
        onChange={() => onToggle(String(run.id))}
        className="shrink-0"
      />
      <span className="text-sm font-medium truncate">{run.name}</span>
      {run.status && (
        <Badge variant="outline" className="text-xs shrink-0">
          {run.status}
        </Badge>
      )}
    </label>
  );
}

function metricLabel(metric: RunComparisonMetric): string {
  return metric.units.length > 0
    ? `${metric.variable_display_name} (${metric.units.join(', ')})`
    : metric.variable_display_name;
}

function seriesLabel(series: RunComparisonSeries, runNames: Map<string, string>): string {
  const runName = runNames.get(series.run_id) ?? series.run_id;
  const unit = series.unit ? ` (${series.unit})` : '';
  return `${runName} - ${series.variable_display_name}${unit}`;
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
      rawPoints: series.point_count,
      latestValue: latest?.value,
      qualitySummary: summarizeQuality(series),
    };
  });
}

function formatValue(value: number | null | undefined): string {
  if (value === null || value === undefined) return '--';
  return Number.isInteger(value)
    ? String(value)
    : value.toLocaleString(undefined, {
        maximumFractionDigits: 4,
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

function plottedPoints(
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

function comparisonPlottedPointCount(comparison: RunComparisonResponse): number {
  return comparison.series.reduce(
    (total, series) => total + plottedPoints(series, comparison.alignment.x_field).length,
    0
  );
}

function comparisonFallbackKey({
  selectedRunIds,
  selectedMetrics,
  eventAnchor,
  phaseFilter,
  requestedUnit,
  compatibilityMode,
}: {
  selectedRunIds: string[];
  selectedMetrics: string[];
  eventAnchor: string;
  phaseFilter: string;
  requestedUnit: string;
  compatibilityMode: 'warn' | 'strict';
}): string {
  return JSON.stringify({
    selectedRunIds,
    selectedMetrics,
    eventAnchor: eventAnchor.trim(),
    phaseFilter: phaseFilter.trim(),
    requestedUnit: requestedUnit.trim(),
    compatibilityMode,
  });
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

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

const DEFAULT_STRICT_COMPATIBILITY_MESSAGE = 'Comparison compatibility check failed';
const INVALID_COMPARISON_REQUEST_MESSAGE = 'Invalid comparison request';

/** Render a single detail entry (a strict warning or FastAPI validation error) to text. */
function formatDetailEntry(entry: unknown): string | null {
  if (typeof entry === 'string') return entry || null;
  if (!isRecord(entry)) return null;
  const code = typeof entry.code === 'string' ? entry.code : null;
  // FastAPI validation errors expose `msg`; strict warnings expose `message`.
  const message =
    typeof entry.message === 'string'
      ? entry.message
      : typeof entry.msg === 'string'
        ? entry.msg
        : null;
  if (code && message) return `${code}: ${message}`;
  return message ?? code;
}

function collectDetailEntries(entries: unknown[]): string[] {
  return entries.map(formatDetailEntry).filter((entry): entry is string => Boolean(entry));
}

function formatStrictComparisonError(err: unknown): string | null {
  if (!isAPIError(err) || !isRecord(err.body)) return null;
  const detail = err.body.detail;

  // Object detail: the structured strict-mode payload {message, warnings: [...]}.
  if (isRecord(detail)) {
    const message =
      typeof detail.message === 'string' && detail.message
        ? detail.message
        : DEFAULT_STRICT_COMPATIBILITY_MESSAGE;
    const warnings = Array.isArray(detail.warnings) ? collectDetailEntries(detail.warnings) : [];
    return warnings.length > 0 ? `${message}: ${warnings.join('; ')}` : message;
  }

  // Array detail comes from FastAPI request validation, not the strict-compat
  // check (which is always object-shaped), so use a neutral request prefix.
  if (Array.isArray(detail)) {
    const entries = collectDetailEntries(detail);
    return entries.length > 0
      ? `${INVALID_COMPARISON_REQUEST_MESSAGE}: ${entries.join('; ')}`
      : null;
  }

  // String detail: a plain HTTPException message.
  if (typeof detail === 'string' && detail) {
    return detail;
  }

  return null;
}

function formatComparisonError(err: unknown): string {
  return (
    formatStrictComparisonError(err) ??
    (err instanceof Error ? err.message : 'Failed to load comparison')
  );
}

/**
 * Choose the error to surface when both comparison requests fail.
 *
 * The selected-metrics request is what the user asked for, so its error wins by
 * default. But when only the available-metrics request carries a structured API
 * detail body, prefer it so those actionable diagnostics are not lost.
 */
export function mostActionableComparisonError(
  selectedReason: unknown,
  availableReason: unknown
): unknown {
  if (formatStrictComparisonError(selectedReason) !== null) return selectedReason;
  if (formatStrictComparisonError(availableReason) !== null) return availableReason;
  return selectedReason;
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
): echarts.EChartsCoreOption {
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
      axisLabel: { color: axisColor, formatter: formatAxisTick },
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

function ComparisonChart({ comparison }: { comparison: RunComparisonResponse }) {
  const { resolvedTheme } = useTheme();
  const option = useMemo(
    () => buildComparisonChartOption(comparison, resolvedTheme === 'dark'),
    [comparison, resolvedTheme]
  );

  const plottedPointCount = comparison.series.reduce((total, series) => {
    if (comparison.alignment.x_field === 'ts_utc') {
      return total + series.points.filter((point) => point.ts_utc).length;
    }
    return total + series.points.length;
  }, 0);

  if (plottedPointCount === 0) {
    return (
      <div className="flex h-72 items-center justify-center text-sm text-muted-foreground">
        No plottable points for the selected alignment.
      </div>
    );
  }

  return (
    <ReactEChartsCore
      echarts={echarts}
      option={option}
      notMerge={true}
      lazyUpdate={true}
      style={{ height: 420, width: '100%' }}
    />
  );
}

interface SmallMultiplePanel {
  key: string;
  runId: string;
  runName: string;
  metricName: string;
  metricLabel: string;
  series: RunComparisonSeries[];
  yExtent: [number, number] | undefined;
}

function useGridColumnCount() {
  const [columns, setColumns] = useState(1);

  useEffect(() => {
    function updateColumns() {
      if (window.innerWidth >= 1280) {
        setColumns(3);
      } else if (window.innerWidth >= 768) {
        setColumns(2);
      } else {
        setColumns(1);
      }
    }
    updateColumns();
    window.addEventListener('resize', updateColumns);
    return () => window.removeEventListener('resize', updateColumns);
  }, []);

  return columns;
}

export function buildSmallMultipleChartOption(
  comparison: RunComparisonResponse,
  isDark: boolean,
  panel: Pick<SmallMultiplePanel, 'runId' | 'metricName' | 'yExtent'>
): echarts.EChartsCoreOption {
  return buildComparisonChartOption(comparison, isDark, {
    seriesFilter: (series) =>
      series.run_id === panel.runId && series.variable_name === panel.metricName,
    yExtent: panel.yExtent,
    showLegend: false,
    dataZoomMode: 'inside',
    compact: true,
  });
}

export function connectComparisonChart(
  chart: ComparisonChartInstance,
  groupId: string,
  connectGroup: (groupId: string) => void = echarts.connect
) {
  chart.group = groupId;
  connectGroup(groupId);
  return () => {
    chart.group = '';
  };
}

export function disconnectComparisonChartGroup(
  groupId: string,
  disconnectGroup: (groupId: string) => void = echarts.disconnect
) {
  disconnectGroup(groupId);
}

function SmallMultipleChart({
  comparison,
  panel,
  onChartReady,
}: {
  comparison: RunComparisonResponse;
  panel: SmallMultiplePanel;
  onChartReady: (chart: ComparisonChartInstance) => () => void;
}) {
  const { resolvedTheme } = useTheme();
  const cleanupRef = useRef<(() => void) | null>(null);
  const option = useMemo(
    () => buildSmallMultipleChartOption(comparison, resolvedTheme === 'dark', panel),
    [comparison, panel, resolvedTheme]
  );
  const handleChartReady = useCallback(
    (chart: ComparisonChartInstance) => {
      cleanupRef.current?.();
      cleanupRef.current = onChartReady(chart);
    },
    [onChartReady]
  );
  useEffect(
    () => () => {
      cleanupRef.current?.();
      cleanupRef.current = null;
    },
    []
  );
  const pointCount = panel.series.reduce(
    (total, series) => total + plottedPoints(series, comparison.alignment.x_field).length,
    0
  );

  return (
    <div className="rounded-lg border bg-background min-w-0" data-testid="small-multiple-panel">
      <div className="flex items-start justify-between gap-3 border-b px-3 py-2">
        <div className="min-w-0">
          <h3 className="truncate text-sm font-semibold">{panel.runName}</h3>
          <p className="truncate text-xs text-muted-foreground">{panel.metricLabel}</p>
        </div>
        <Badge variant="outline" className="shrink-0 text-[11px]">
          {pointCount}
        </Badge>
      </div>
      {pointCount === 0 ? (
        <div className="flex h-56 items-center justify-center px-4 text-center text-xs text-muted-foreground">
          No plottable points.
        </div>
      ) : (
        <ReactEChartsCore
          echarts={echarts}
          option={option}
          notMerge={true}
          lazyUpdate={true}
          onChartReady={handleChartReady}
          style={{ height: 240, width: '100%' }}
        />
      )}
    </div>
  );
}

function SmallMultiplesGrid({ comparison }: { comparison: RunComparisonResponse }) {
  const columns = useGridColumnCount();
  const reactId = useId();
  const chartGroupId = useMemo(() => `comparison-grid-${reactId.replace(/:/g, '')}`, [reactId]);
  const chartInstances = useRef(new Set<ComparisonChartInstance>());
  const registerChart = useCallback(
    (chart: ComparisonChartInstance) => {
      chartInstances.current.add(chart);
      const cleanupChart = connectComparisonChart(chart, chartGroupId);
      return () => {
        chartInstances.current.delete(chart);
        cleanupChart();
      };
    },
    [chartGroupId]
  );
  const metricExtents = useMemo(() => comparisonMetricExtents(comparison), [comparison]);
  const panels = useMemo<SmallMultiplePanel[]>(() => {
    const runNames = new Map(comparison.runs.map((run) => [run.id, run.name]));
    const seriesByRunMetric = new Map<string, RunComparisonSeries[]>();
    for (const series of comparison.series) {
      const key = `${series.run_id}::${series.variable_name}`;
      const bucket = seriesByRunMetric.get(key) ?? [];
      bucket.push(series);
      seriesByRunMetric.set(key, bucket);
    }
    return comparison.runs.flatMap((run) =>
      comparison.metrics.map((metric) => {
        const key = `${run.id}::${metric.variable_name}`;
        return {
          key,
          runId: run.id,
          runName: runNames.get(run.id) ?? run.id,
          metricName: metric.variable_name,
          metricLabel: metricLabel(metric),
          series: seriesByRunMetric.get(key) ?? [],
          yExtent: metricExtents.get(metric.variable_name),
        };
      })
    );
  }, [comparison, metricExtents]);

  const rows = useMemo(() => {
    const chunked: SmallMultiplePanel[][] = [];
    for (let index = 0; index < panels.length; index += columns) {
      chunked.push(panels.slice(index, index + columns));
    }
    return chunked;
  }, [columns, panels]);

  useEffect(
    () => () => {
      for (const chart of chartInstances.current) {
        chart.group = '';
      }
      chartInstances.current.clear();
      disconnectComparisonChartGroup(chartGroupId);
    },
    [chartGroupId]
  );

  if (panels.length === 0 || comparison.metrics.length === 0) {
    return (
      <div className="flex h-64 items-center justify-center text-sm text-muted-foreground">
        No grid panels available.
      </div>
    );
  }

  return (
    <div data-testid="small-multiples-grid" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          {comparison.runs.length} runs · {comparison.metrics.length} metrics · synchronized axes
        </p>
        <Badge variant="secondary" className="text-xs">
          Virtualized
        </Badge>
      </div>
      {comparison.missing_series.length > 0 && (
        <div
          className="flex flex-wrap items-center gap-2 rounded-md border border-dashed px-3 py-2 text-xs text-muted-foreground"
          data-testid="grid-missing-series-summary"
        >
          <span className="font-medium text-foreground">
            {comparison.missing_series.length} missing series
          </span>
          {comparison.missing_series.slice(0, 3).map((item) => (
            <Badge
              key={`${item.run_id}-${item.variable_name}`}
              variant="outline"
              className="text-[11px]"
            >
              {item.variable_name}
            </Badge>
          ))}
          {comparison.missing_series.length > 3 && (
            <span>+{comparison.missing_series.length - 3} more</span>
          )}
        </div>
      )}
      <FixedSizeList
        height={Math.min(760, rows.length * (GRID_PANEL_HEIGHT + GRID_ROW_GAP))}
        itemCount={rows.length}
        itemSize={GRID_PANEL_HEIGHT + GRID_ROW_GAP}
        overscanCount={2}
        width="100%"
      >
        {({ index, style }: ListChildComponentProps) => (
          <div
            style={style}
            className="grid gap-4 pr-2"
            data-testid="small-multiples-row"
            data-columns={rows[index].length}
          >
            <div
              className="grid gap-4"
              style={{ gridTemplateColumns: `repeat(${rows[index].length}, minmax(0, 1fr))` }}
            >
              {rows[index].map((panel) => (
                <SmallMultipleChart
                  key={panel.key}
                  comparison={comparison}
                  panel={panel}
                  onChartReady={registerChart}
                />
              ))}
            </div>
          </div>
        )}
      </FixedSizeList>
    </div>
  );
}

function ComparisonWarnings({ comparison }: { comparison: RunComparisonResponse }) {
  if (comparison.warnings.length === 0) return null;

  return (
    <div className="space-y-2" data-testid="comparison-warnings">
      {comparison.warnings.map((warning, index) => {
        const detail = warning.detail ?? {};
        return (
          <div
            key={`${warning.code}-${String(detail.run_id ?? 'all')}-${String(detail.variable_name ?? index)}`}
            className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-950 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100"
          >
            <div className="font-medium">{warning.code}</div>
            <div>{warning.message}</div>
          </div>
        );
      })}
    </div>
  );
}

function MissingSeriesSummary({
  comparison,
  runNames,
}: {
  comparison: RunComparisonResponse;
  runNames: Map<string, string>;
}) {
  if (comparison.missing_series.length === 0) return null;

  return (
    <div
      className="flex flex-wrap items-center gap-2 border-t px-4 py-3 text-xs text-muted-foreground"
      data-testid="missing-series-list"
    >
      <span className="font-medium text-foreground">
        {comparison.missing_series.length} missing series
      </span>
      {comparison.missing_series.map((item) => (
        <Badge key={`${item.run_id}-${item.variable_name}`} variant="outline" className="text-xs">
          {runNames.get(item.run_id) ?? item.run_id}: {item.variable_name}
        </Badge>
      ))}
    </div>
  );
}

function ComparisonResultsTable({
  comparison,
  runNames,
}: {
  comparison: RunComparisonResponse;
  runNames: Map<string, string>;
}) {
  const rows = comparisonSeriesTableRows(comparison, runNames);

  return (
    <div className="overflow-x-auto" data-testid="comparison-series-table">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Run</TableHead>
            <TableHead>Metric</TableHead>
            <TableHead>Unit</TableHead>
            <TableHead className="text-right">Plotted</TableHead>
            <TableHead className="text-right">Raw</TableHead>
            <TableHead className="text-right">Latest</TableHead>
            <TableHead>Quality</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={row.key}>
              <TableCell className="max-w-56 truncate font-medium">{row.runName}</TableCell>
              <TableCell>{row.metricName}</TableCell>
              <TableCell>{row.unit}</TableCell>
              <TableCell className="text-right">{row.plottedPoints}</TableCell>
              <TableCell className="text-right">{row.rawPoints}</TableCell>
              <TableCell className="text-right">{formatValue(row.latestValue)}</TableCell>
              <TableCell className="whitespace-nowrap text-muted-foreground">
                {row.qualitySummary}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

export default function ComparisonView() {
  const {
    selectedRunIds,
    selectedMetrics,
    alignmentMode,
    viewMode,
    addRun,
    removeRun,
    toggleMetric,
    setAlignmentMode,
    setViewMode,
    updateParams,
  } = useComparisonParams();

  const [allRuns, setAllRuns] = useState<RunSummary[]>([]);
  const [runCache, setRunCache] = useState<Map<string, RunSummary>>(new Map());
  const [runsTotal, setRunsTotal] = useState(0);
  const [runsOffset, setRunsOffset] = useState(0);
  const [availableMetrics, setAvailableMetrics] = useState<RunComparisonMetric[]>([]);
  const [comparison, setComparison] = useState<RunComparisonResponse | null>(null);
  const [alignmentFallbackNotice, setAlignmentFallbackNotice] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [debouncedSearch] = useDebounce(search, 300);
  const [selectionNotice, setSelectionNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [comparisonError, setComparisonError] = useState<string | null>(null);
  const [eventAnchor, setEventAnchor] = useState('');
  const [phaseFilter, setPhaseFilter] = useState('');
  const [requestedUnit, setRequestedUnit] = useState('');
  const [compatibilityMode, setCompatibilityMode] = useState<'warn' | 'strict'>('warn');
  const runsRequestControllerRef = useRef<AbortController | null>(null);
  const comparisonRequestControllerRef = useRef<AbortController | null>(null);
  const setAlignmentModeRef = useRef(setAlignmentMode);
  const fallbackNoticeKeyRef = useRef<string | null>(null);
  const fallbackRelativeResultRef = useRef<FallbackComparisonCache | null>(null);

  const loadRuns = useCallback(async () => {
    runsRequestControllerRef.current?.abort();
    const controller = new AbortController();
    runsRequestControllerRef.current = controller;
    setLoadError(null);
    setLoading(true);
    try {
      const response = await runsAPI.list(
        {
          limit: RUN_SELECTOR_PAGE_SIZE,
          offset: runsOffset,
          ...(debouncedSearch.trim() ? { search: debouncedSearch.trim() } : {}),
        },
        { signal: controller.signal }
      );
      if (controller.signal.aborted) return;
      if (response.total > 0 && runsOffset >= response.total) {
        setRunsOffset(
          Math.floor((response.total - 1) / RUN_SELECTOR_PAGE_SIZE) * RUN_SELECTOR_PAGE_SIZE
        );
        return;
      }
      setAllRuns(response.runs ?? []);
      setRunsTotal(response.total);
      setRunCache((previous) => {
        const next = new Map(previous);
        for (const run of response.runs) next.set(String(run.id), run);
        return next;
      });
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err, { context: 'ComparisonView.loadRuns' });
      setLoadError(err instanceof Error ? err.message : 'Failed to load runs');
    } finally {
      if (runsRequestControllerRef.current === controller) {
        runsRequestControllerRef.current = null;
        if (!controller.signal.aborted) setLoading(false);
      }
    }
  }, [debouncedSearch, runsOffset]);

  useEffect(() => {
    void loadRuns();
    return () => runsRequestControllerRef.current?.abort();
  }, [loadRuns]);

  useEffect(() => {
    setAlignmentModeRef.current = setAlignmentMode;
  }, [setAlignmentMode]);

  const loadComparison = useCallback(async () => {
    comparisonRequestControllerRef.current?.abort();

    if (selectedRunIds.length === 0) {
      comparisonRequestControllerRef.current = null;
      setComparison(null);
      setAvailableMetrics([]);
      setComparisonError(null);
      setAlignmentFallbackNotice(null);
      fallbackNoticeKeyRef.current = null;
      fallbackRelativeResultRef.current = null;
      setComparisonLoading(false);
      return;
    }

    const controller = new AbortController();
    comparisonRequestControllerRef.current = controller;
    const fallbackKey = comparisonFallbackKey({
      selectedRunIds,
      selectedMetrics,
      eventAnchor,
      phaseFilter,
      requestedUnit,
      compatibilityMode,
    });
    const canReuseFallback =
      alignmentMode === 'relative' && fallbackNoticeKeyRef.current === fallbackKey;
    const cachedFallbackResult =
      canReuseFallback && fallbackRelativeResultRef.current?.key === fallbackKey
        ? fallbackRelativeResultRef.current.result
        : null;

    setComparisonError(null);
    if (!canReuseFallback) {
      setAlignmentFallbackNotice(null);
      fallbackNoticeKeyRef.current = null;
      fallbackRelativeResultRef.current = null;
    }
    if (cachedFallbackResult) {
      fallbackRelativeResultRef.current = null;
      setAvailableMetrics(cachedFallbackResult.available);
      setComparison(cachedFallbackResult.comparison);
      setComparisonLoading(false);
      return;
    }

    setComparisonLoading(true);
    const comparisonContext = {
      ...(eventAnchor.trim() ? { event_anchor: eventAnchor.trim() } : {}),
      ...(phaseFilter.trim() ? { phase_filter: phaseFilter.trim() } : {}),
      ...(requestedUnit.trim() ? { requested_unit: requestedUnit.trim() } : {}),
      ...(compatibilityMode === 'strict' ? { compatibility_mode: compatibilityMode } : {}),
    };

    try {
      async function fetchComparisonForAlignment(mode: 'absolute' | 'relative') {
        if (selectedMetrics.length === 0) {
          const response = await runsAPI.compare(
            {
              run_ids: selectedRunIds,
              alignment: mode,
              ...comparisonContext,
            },
            { signal: controller.signal }
          );
          return { available: response.metrics, comparison: response };
        }

        const [availableResult, selectedResult] = await Promise.allSettled([
          runsAPI.compare(
            {
              run_ids: selectedRunIds,
              alignment: mode,
              ...comparisonContext,
            },
            { signal: controller.signal }
          ),
          runsAPI.compare(
            {
              run_ids: selectedRunIds,
              metrics: selectedMetrics,
              alignment: mode,
              ...comparisonContext,
            },
            { signal: controller.signal }
          ),
        ]);

        if (selectedResult.status === 'rejected') {
          if (!controller.signal.aborted) {
            setAvailableMetrics(
              availableResult.status === 'fulfilled' ? availableResult.value.metrics : []
            );
          }
          // When both requests fail, surface whichever error carries the more
          // actionable strict-compat detail rather than always preferring selected.
          throw availableResult.status === 'rejected'
            ? mostActionableComparisonError(selectedResult.reason, availableResult.reason)
            : selectedResult.reason;
        }
        if (availableResult.status === 'rejected') {
          if (!controller.signal.aborted) {
            setAvailableMetrics([]);
          }
          throw availableResult.reason;
        }
        return {
          available: availableResult.value.metrics,
          comparison: selectedResult.value,
        };
      }

      let result = await fetchComparisonForAlignment(alignmentMode);
      if (controller.signal.aborted) return;

      if (alignmentMode === 'absolute' && shouldFallbackToRelativeAlignment(result.comparison)) {
        result = await fetchComparisonForAlignment('relative');
        if (controller.signal.aborted) return;
        fallbackNoticeKeyRef.current = fallbackKey;
        fallbackRelativeResultRef.current = { key: fallbackKey, result };
        setAlignmentFallbackNotice(RELATIVE_ALIGNMENT_FALLBACK_NOTICE);
        setAlignmentModeRef.current('relative');
      }

      setAvailableMetrics(result.available);
      setComparison(result.comparison);
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err, { context: 'ComparisonView.loadComparison' });
      setComparison(null);
      setAlignmentFallbackNotice(null);
      setComparisonError(formatComparisonError(err));
    } finally {
      if (comparisonRequestControllerRef.current === controller) {
        comparisonRequestControllerRef.current = null;
        if (!controller.signal.aborted) setComparisonLoading(false);
      }
    }
  }, [
    selectedRunIds,
    selectedMetrics,
    alignmentMode,
    eventAnchor,
    phaseFilter,
    requestedUnit,
    compatibilityMode,
  ]);

  useEffect(() => {
    void loadComparison();
    return () => comparisonRequestControllerRef.current?.abort();
  }, [loadComparison]);

  const runLookup = useMemo(() => {
    const lookup = new Map<string, { id: string; name: string }>();
    for (const run of comparison?.runs ?? []) {
      lookup.set(String(run.id), { id: String(run.id), name: run.name });
    }
    for (const run of runCache.values()) {
      lookup.set(String(run.id), { id: String(run.id), name: run.name });
    }
    return lookup;
  }, [comparison, runCache]);
  const selectedRuns = selectedRunIds.map(
    (runId) => runLookup.get(runId) ?? { id: runId, name: runId }
  );
  const workspaceHasNoRuns =
    !loading && !loadError && runsTotal === 0 && debouncedSearch.trim() === '';
  const runNames = useMemo(() => {
    const names = new Map<string, string>();
    for (const [runId, run] of runLookup) {
      names.set(runId, run.name);
    }
    return names;
  }, [runLookup]);

  const toggleRun = useCallback(
    (runId: string) => {
      if (selectedRunIds.includes(runId)) {
        removeRun(runId);
        setSelectionNotice(null);
      } else if (selectedRunIds.length >= MAX_COMPARISON_RUNS) {
        setSelectionNotice(`Comparisons are limited to ${MAX_COMPARISON_RUNS} runs.`);
      } else {
        addRun(runId);
        setSelectionNotice(null);
      }
    },
    [selectedRunIds, addRun, removeRun]
  );

  const clearMetrics = useCallback(() => {
    updateParams({ selectedMetrics: [] });
  }, [updateParams]);

  return (
    <div className="px-4 py-4 lg:px-6 2xl:px-8">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-4 border-b pb-4">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold">Compare Runs</h1>
          <div className="mt-2 flex flex-wrap gap-2" data-testid="selected-runs-chips">
            {selectedRuns.length === 0 ? (
              <span className="text-sm text-muted-foreground">No runs selected</span>
            ) : (
              selectedRuns.map((run) => (
                <Badge
                  key={run.id}
                  variant="secondary"
                  className="flex max-w-72 items-center gap-1 pr-1"
                  data-testid={`selected-run-chip-${run.id}`}
                >
                  <span className="truncate">{run.name}</span>
                  <button
                    type="button"
                    onClick={() => removeRun(String(run.id))}
                    aria-label={`Remove ${run.name}`}
                    className="ml-1 rounded-sm hover:bg-muted"
                  >
                    <IconX className="h-3 w-3" />
                  </button>
                </Badge>
              ))
            )}
          </div>
          {selectedMetrics.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-2" data-testid="selected-metrics-chips">
              {selectedMetrics.map((metric) => (
                <Badge key={metric} variant="outline" className="text-xs">
                  {metric}
                </Badge>
              ))}
            </div>
          )}
        </div>

        <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto sm:justify-end">
          <div
            className="flex items-center gap-1 rounded-md border p-0.5"
            data-testid="view-toggle"
          >
            <Toggle
              pressed={viewMode === 'overlay'}
              onPressedChange={() => setViewMode('overlay')}
              size="sm"
              aria-label="Overlay view"
            >
              <IconChartLine className="mr-1 h-4 w-4" />
              Overlay
            </Toggle>
            <Toggle
              pressed={viewMode === 'grid'}
              onPressedChange={() => setViewMode('grid')}
              size="sm"
              aria-label="Grid view"
            >
              <IconLayoutGrid className="mr-1 h-4 w-4" />
              Grid
            </Toggle>
          </div>
          <div
            className="flex items-center gap-1 rounded-md border p-0.5"
            data-testid="alignment-toggle"
          >
            <Toggle
              pressed={alignmentMode === 'absolute'}
              onPressedChange={() => setAlignmentMode('absolute')}
              size="sm"
              aria-label="Absolute time"
            >
              <IconClock className="mr-1 h-4 w-4" />
              Absolute
            </Toggle>
            <Toggle
              pressed={alignmentMode === 'relative'}
              onPressedChange={() => setAlignmentMode('relative')}
              size="sm"
              aria-label="Relative time"
            >
              <IconArrowsJoin className="mr-1 h-4 w-4" />
              Relative
            </Toggle>
          </div>
          <div
            className="flex items-center gap-1 rounded-md border p-0.5"
            data-testid="compatibility-toggle"
          >
            <Toggle
              pressed={compatibilityMode === 'warn'}
              onPressedChange={() => setCompatibilityMode('warn')}
              size="sm"
              aria-label="Warn compatibility mode"
            >
              Warn
            </Toggle>
            <Toggle
              pressed={compatibilityMode === 'strict'}
              onPressedChange={() => setCompatibilityMode('strict')}
              size="sm"
              aria-label="Strict compatibility mode"
            >
              Strict
            </Toggle>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div
          className={`${selectedRunIds.length > 0 ? 'order-1' : 'order-2'} min-w-0 space-y-4 xl:order-1`}
        >
          <Card className="min-h-[520px]">
            <CardHeader className="border-b pb-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <CardTitle className="text-base">Analysis</CardTitle>
                  {comparison && (
                    <p className="mt-1 text-sm text-muted-foreground">
                      {comparison.runs.length} runs · {comparison.metrics.length} metrics ·{' '}
                      {comparison.alignment.mode} time
                    </p>
                  )}
                </div>
                {selectedRunIds.length > 0 && (
                  <div className="flex items-center gap-2">
                    {comparisonLoading && comparison && (
                      <Badge variant="outline" className="text-xs">
                        Updating
                      </Badge>
                    )}
                    <Button variant="outline" size="sm" onClick={loadComparison}>
                      <IconRefresh className="mr-2 h-4 w-4" />
                      Retry
                    </Button>
                  </div>
                )}
              </div>
            </CardHeader>
            <CardContent className="p-4">
              {selectedRunIds.length === 0 ? (
                <div className="flex h-[420px] flex-col items-center justify-center text-center text-muted-foreground">
                  <IconChartLine className="mb-3 h-12 w-12 opacity-30" />
                  <p className="text-sm">
                    {workspaceHasNoRuns
                      ? 'This workspace has no runs to compare'
                      : 'Select runs from the side rail to begin comparison'}
                  </p>
                </div>
              ) : comparisonError ? (
                <div className="flex h-[420px] flex-col items-center justify-center gap-3 text-center">
                  <p className="text-sm text-destructive">{comparisonError}</p>
                  <Button variant="outline" size="sm" onClick={loadComparison}>
                    Retry
                  </Button>
                </div>
              ) : comparisonLoading && !comparison ? (
                <div className="flex h-[420px] items-center justify-center">
                  <div className="h-6 w-6 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
                </div>
              ) : comparison ? (
                <div className="space-y-4">
                  {alignmentFallbackNotice && (
                    <div
                      className="rounded-md border border-blue-200 bg-blue-50 px-3 py-2 text-sm text-blue-950 dark:border-blue-900 dark:bg-blue-950 dark:text-blue-100"
                      data-testid="alignment-fallback-notice"
                    >
                      {alignmentFallbackNotice}
                    </div>
                  )}
                  <ComparisonWarnings comparison={comparison} />
                  {viewMode === 'grid' ? (
                    <SmallMultiplesGrid comparison={comparison} />
                  ) : (
                    <ComparisonChart comparison={comparison} />
                  )}
                </div>
              ) : (
                <div className="flex h-[420px] items-center justify-center text-sm text-muted-foreground">
                  No comparison data returned.
                </div>
              )}
            </CardContent>
          </Card>

          {comparison && (
            <Card>
              <CardHeader className="border-b pb-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <CardTitle className="text-base">Series Table</CardTitle>
                  <Badge variant="outline" className="text-xs">
                    {comparison.series.length} series
                  </Badge>
                </div>
              </CardHeader>
              <CardContent className="p-0">
                <ComparisonResultsTable comparison={comparison} runNames={runNames} />
                <MissingSeriesSummary comparison={comparison} runNames={runNames} />
              </CardContent>
            </Card>
          )}
        </div>

        <aside
          className={`${selectedRunIds.length > 0 ? 'order-2' : 'order-1'} space-y-4 xl:sticky xl:top-4 xl:order-2 xl:max-h-[calc(100vh-2rem)] xl:overflow-y-auto`}
        >
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-base">Runs</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <Input
                placeholder="Search runs..."
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setRunsOffset(0);
                }}
                data-testid="run-search-input"
              />
              <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
                <span>
                  {workspaceHasNoRuns
                    ? 'No runs available'
                    : `${selectedRunIds.length} of ${MAX_COMPARISON_RUNS} selected`}
                </span>
                <span>{runsTotal} matching runs</span>
              </div>
              {selectionNotice && (
                <output className="block text-xs text-destructive">{selectionNotice}</output>
              )}

              {loadError ? (
                <div className="flex flex-col items-center gap-2 py-4 text-center">
                  <p className="text-sm text-destructive">{loadError}</p>
                  <Button variant="outline" size="sm" onClick={loadRuns}>
                    Retry
                  </Button>
                </div>
              ) : loading ? (
                <div className="flex justify-center py-6">
                  <div className="h-5 w-5 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
                </div>
              ) : (
                <fieldset
                  className="m-0 max-h-72 min-w-0 space-y-0.5 overflow-y-auto border-0 p-0"
                  aria-label="Available runs"
                >
                  {allRuns.length === 0 ? (
                    <p className="py-4 text-center text-sm text-muted-foreground">
                      {search ? 'No runs match your search' : 'No runs available'}
                    </p>
                  ) : (
                    allRuns.map((run) => (
                      <RunSelectorRow
                        key={run.id}
                        run={run}
                        isSelected={selectedRunIds.includes(String(run.id))}
                        onToggle={toggleRun}
                        disabled={
                          !selectedRunIds.includes(String(run.id)) &&
                          selectedRunIds.length >= MAX_COMPARISON_RUNS
                        }
                      />
                    ))
                  )}
                </fieldset>
              )}
              {runsTotal > 0 && (
                <div className="flex items-center justify-between border-t pt-3">
                  <span className="text-xs text-muted-foreground">
                    Page {Math.floor(runsOffset / RUN_SELECTOR_PAGE_SIZE) + 1} of{' '}
                    {Math.ceil(runsTotal / RUN_SELECTOR_PAGE_SIZE)}
                  </span>
                  <div className="flex gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={runsOffset === 0}
                      onClick={() =>
                        setRunsOffset(Math.max(0, runsOffset - RUN_SELECTOR_PAGE_SIZE))
                      }
                    >
                      Previous
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={runsOffset + RUN_SELECTOR_PAGE_SIZE >= runsTotal}
                      onClick={() => setRunsOffset(runsOffset + RUN_SELECTOR_PAGE_SIZE)}
                    >
                      Next
                    </Button>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>

          {selectedRunIds.length > 0 && (
            <>
              <Card>
                <CardHeader className="pb-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <CardTitle className="text-base">Metrics</CardTitle>
                    {selectedMetrics.length > 0 && (
                      <Button variant="ghost" size="sm" onClick={clearMetrics}>
                        Show all
                      </Button>
                    )}
                  </div>
                </CardHeader>
                <CardContent>
                  {comparisonLoading && availableMetrics.length === 0 ? (
                    <div className="h-10 animate-pulse rounded-md bg-muted" />
                  ) : availableMetrics.length === 0 ? (
                    <p className="text-sm text-muted-foreground">No numeric metrics returned.</p>
                  ) : (
                    <div className="flex flex-wrap gap-2" data-testid="metric-selector">
                      {availableMetrics.map((metric) => {
                        const selected =
                          selectedMetrics.length === 0 ||
                          selectedMetrics.includes(metric.variable_name);
                        return (
                          <Button
                            key={metric.variable_name}
                            variant={selected ? 'default' : 'outline'}
                            size="sm"
                            onClick={() => toggleMetric(metric.variable_name)}
                            data-testid={`metric-toggle-${metric.variable_name}`}
                          >
                            {metricLabel(metric)}
                          </Button>
                        );
                      })}
                    </div>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-base">Context</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                  <div className="space-y-1.5">
                    <Label htmlFor="comparison-event-anchor">Event anchor</Label>
                    <Input
                      id="comparison-event-anchor"
                      placeholder="inoculation"
                      value={eventAnchor}
                      onChange={(event) => setEventAnchor(event.target.value)}
                      data-testid="event-anchor-input"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="comparison-phase-filter">Phase filter</Label>
                    <Input
                      id="comparison-phase-filter"
                      placeholder="production"
                      value={phaseFilter}
                      onChange={(event) => setPhaseFilter(event.target.value)}
                      data-testid="phase-filter-input"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="comparison-requested-unit">Requested unit</Label>
                    <Input
                      id="comparison-requested-unit"
                      placeholder="g/L"
                      value={requestedUnit}
                      onChange={(event) => setRequestedUnit(event.target.value)}
                      data-testid="requested-unit-input"
                    />
                  </div>
                </CardContent>
              </Card>
            </>
          )}
        </aside>
      </div>
    </div>
  );
}
