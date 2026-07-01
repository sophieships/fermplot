'use client';

import { LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  ToolboxComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useTheme } from 'next-themes';
import type { RunDataResponse } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import {
  buildRunTimeSeriesSeries,
  hasRunTimeSeriesPoints,
  type RunAssayOverlay,
} from './run-time-series-options';

echarts.use([
  ToolboxComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DataZoomComponent,
  LineChart,
  ScatterChart,
  CanvasRenderer,
]);

const SERIES_COLORS = [
  '#2563eb',
  '#22c55e',
  '#f59e42',
  '#a855f7',
  '#ec4899',
  '#14b8a6',
  '#f43f5e',
  '#8b5cf6',
  '#06b6d4',
  '#84cc16',
];

const SERIES_COLORS_DARK = [
  '#60a5fa',
  '#34d399',
  '#fbbf24',
  '#c084fc',
  '#f472b6',
  '#2dd4bf',
  '#fb7185',
  '#a78bfa',
  '#22d3ee',
  '#a3e635',
];

interface RunTimeSeriesChartProps {
  data: RunDataResponse;
  assayResults?: AssayResultRead[];
  samples?: SampleRead[];
}

export function RunTimeSeriesChart({ data, assayResults, samples }: RunTimeSeriesChartProps) {
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme === 'dark';

  if (!hasRunTimeSeriesPoints(data)) {
    return (
      <div className="flex items-center justify-center py-16 text-muted-foreground">
        No data points available for this run.
      </div>
    );
  }

  const colors = isDark ? SERIES_COLORS_DARK : SERIES_COLORS;
  const axisColor = isDark ? '#e5e7eb' : '#333';
  const gridColor = isDark ? '#27272a' : '#e5e7eb';

  const overlay: RunAssayOverlay | undefined =
    assayResults && assayResults.length > 0
      ? { results: assayResults, samples: samples ?? [] }
      : undefined;
  const series = buildRunTimeSeriesSeries(data, colors, overlay);

  const option: echarts.EChartsCoreOption = {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      textStyle: { color: axisColor },
      backgroundColor: isDark ? '#23272e' : '#fff',
      borderColor: isDark ? '#52525b' : '#d1d5db',
      borderWidth: 1,
    },
    legend: {
      type: 'scroll',
      top: 0,
      textStyle: { color: axisColor },
    },
    toolbox: {
      feature: {
        dataZoom: { yAxisIndex: 'none' },
        restore: {},
        saveAsImage: {},
      },
      iconStyle: { borderColor: axisColor },
    },
    grid: {
      left: '3%',
      right: '4%',
      bottom: '15%',
      top: 50,
      containLabel: true,
    },
    dataZoom: [
      { type: 'inside', start: 0, end: 100 },
      { type: 'slider', start: 0, end: 100 },
    ],
    xAxis: {
      type: 'value',
      name: 'Time (h)',
      nameLocation: 'middle',
      nameGap: 30,
      axisLine: { lineStyle: { color: axisColor } },
      splitLine: { lineStyle: { color: gridColor } },
      axisLabel: { color: axisColor },
      nameTextStyle: { color: axisColor },
    },
    yAxis: {
      type: 'value',
      axisLine: { lineStyle: { color: axisColor } },
      splitLine: { lineStyle: { color: gridColor } },
      axisLabel: { color: axisColor },
    },
    series,
  };

  return (
    <ReactEChartsCore
      echarts={echarts}
      option={option}
      notMerge={true}
      lazyUpdate={true}
      style={{ height: 450, width: '100%' }}
    />
  );
}
