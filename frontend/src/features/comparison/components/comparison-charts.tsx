'use client';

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
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { FixedSizeList, type ListChildComponentProps } from 'react-window';
import { Badge } from '@/components/ui/badge';
import { useChartTheme } from '@/lib/chart-theme';
import type { RunComparisonResponse, RunComparisonSeries } from '@/lib/validation/runs.schema';
import {
  buildComparisonChartOption,
  buildSmallMultipleChartOption,
  comparisonMetricExtents,
  metricLabel,
  plottedPoints,
  type SmallMultiplePanel,
} from '../lib/comparison-chart-options';

echarts.use([
  AxisPointerComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DataZoomComponent,
  LineChart,
  CanvasRenderer,
]);

const GRID_PANEL_HEIGHT = 320;
const GRID_ROW_GAP = 16;

export type ComparisonChartInstance = echarts.EChartsType & { group?: string };

export function ComparisonChart({
  comparison,
  runSlots,
}: {
  comparison: RunComparisonResponse;
  /** Per-run colour slots, owned by the view so every panel agrees. */
  runSlots: ReadonlyMap<string, number>;
}) {
  const theme = useChartTheme();
  const option = useMemo(
    () => buildComparisonChartOption(comparison, theme, { runSlots }),
    [comparison, theme, runSlots]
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
      style={{ height: 420, width: '100%' }}
    />
  );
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
  runSlots,
  onChartReady,
}: {
  comparison: RunComparisonResponse;
  panel: SmallMultiplePanel;
  runSlots: ReadonlyMap<string, number>;
  onChartReady: (chart: ComparisonChartInstance) => () => void;
}) {
  const theme = useChartTheme();
  const cleanupRef = useRef<(() => void) | null>(null);
  const option = useMemo(
    () => buildSmallMultipleChartOption(comparison, theme, panel, runSlots),
    [comparison, panel, theme, runSlots]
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
          onChartReady={handleChartReady}
          style={{ height: 240, width: '100%' }}
        />
      )}
    </div>
  );
}

export function SmallMultiplesGrid({
  comparison,
  runSlots,
}: {
  comparison: RunComparisonResponse;
  runSlots: ReadonlyMap<string, number>;
}) {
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
                  runSlots={runSlots}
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
