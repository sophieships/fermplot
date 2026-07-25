'use client';
import { BarChart, type BarSeriesOption } from 'echarts/charts';
import {
  GridComponent,
  type GridComponentOption,
  LegendComponent,
  type LegendComponentOption,
  ToolboxComponent,
  type ToolboxComponentOption,
  TooltipComponent,
  type TooltipComponentOption,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useTheme } from 'next-themes';
import { useMemo } from 'react';
import type { BioprocessRow } from '@/app/(dashboard)/analytics/demo-data/types';

echarts.use([
  ToolboxComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  BarChart,
  CanvasRenderer,
]);

/** Narrows series to the registered charts; component keys stay open, so see the test. */
export type BioprocessChartOption = echarts.ComposeOption<
  | BarSeriesOption
  | GridComponentOption
  | LegendComponentOption
  | ToolboxComponentOption
  | TooltipComponentOption
>;

interface BioprocessChartEchartsProps {
  data: BioprocessRow[];
}

export function buildBioprocessChartOption(
  data: BioprocessRow[],
  isDark: boolean
): BioprocessChartOption {
  const theme = {
    background: isDark ? '#18181b' : '#fff',
    axis: isDark ? '#e5e7eb' : '#333',
    grid: isDark ? '#27272a' : '#e5e7eb',
    bars: isDark ? ['#60a5fa', '#34d399', '#fbbf24'] : ['#2563eb', '#22c55e', '#f59e42'],
    tooltip: {
      background: isDark ? '#23272e' : '#fff',
      border: isDark ? '#52525b' : '#d1d5db',
    },
  };

  const labelOption: BarSeriesOption['label'] = {
    show: true,
    position: 'top',
    fontSize: 12,
    color: theme.axis,
    formatter: '{c}',
  };

  const batchIds = data.map((row) => row.batchId);
  const initialSubstrate = data.map((row) => row.initialSubstrateConcentration);
  const finalYield = data.map((row) => row.finalProductYield);
  const peakDensity = data.map((row) => row.peakCellDensity);

  return {
    backgroundColor: theme.background,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      textStyle: { color: theme.axis },
      backgroundColor: theme.tooltip.background,
      borderColor: theme.tooltip.border,
      borderWidth: 1,
      extraCssText: 'box-shadow: 0 2px 8px rgba(0,0,0,0.15);',
    },
    legend: {
      data: ['Initial Substrate (g/L)', 'Final Yield (g/L)', 'Peak Cell Density (OD600)'],
      top: 10,
      textStyle: { color: theme.axis, fontWeight: 'bold' },
    },
    toolbox: {
      show: true,
      orient: 'vertical',
      left: 'right',
      top: 'center',
      feature: {
        mark: { show: true },
        dataView: { show: true, readOnly: false },
        magicType: { show: true, type: ['line', 'bar', 'stack'] },
        restore: { show: true },
        saveAsImage: { show: true },
      },
      iconStyle: { borderColor: theme.axis },
    },
    grid: {
      left: '3%',
      right: '4%',
      bottom: '8%',
      containLabel: true,
    },
    xAxis: [
      {
        type: 'category',
        axisTick: { show: false },
        data: batchIds,
        name: 'Batch ID',
        nameLocation: 'middle',
        nameGap: 30,
        axisLine: { lineStyle: { color: theme.axis } },
        axisLabel: { color: theme.axis },
        nameTextStyle: { color: theme.axis },
      },
    ],
    yAxis: [
      {
        type: 'value',
        name: 'Value',
        axisLine: { lineStyle: { color: theme.axis } },
        splitLine: { lineStyle: { color: theme.grid } },
        axisLabel: { color: theme.axis },
        nameTextStyle: { color: theme.axis },
      },
    ],
    series: [
      {
        name: 'Initial Substrate (g/L)',
        type: 'bar',
        label: labelOption,
        emphasis: { focus: 'series' },
        data: initialSubstrate,
        itemStyle: { color: theme.bars[0] },
      },
      {
        name: 'Final Yield (g/L)',
        type: 'bar',
        label: labelOption,
        emphasis: { focus: 'series' },
        data: finalYield,
        itemStyle: { color: theme.bars[1] },
      },
      {
        name: 'Peak Cell Density (OD600)',
        type: 'bar',
        label: labelOption,
        emphasis: { focus: 'series' },
        data: peakDensity,
        itemStyle: { color: theme.bars[2] },
      },
    ],
  };
}

export function Chart({ data }: BioprocessChartEchartsProps) {
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme === 'dark';

  const option = useMemo(() => buildBioprocessChartOption(data, isDark), [data, isDark]);

  // lazyUpdate makes setOption park the work in PENDING_UPDATE and call wakeUp()
  // instead of running it (echarts/lib/core/echarts.js:396). The eager path runs
  // update() and _zr.flush() inline, so the paint cannot be stranded. Deferred, it
  // depends on a frame arriving and completing, and when that does not happen the
  // canvas keeps showing an earlier frame -- axes and legend, no series (#449).
  //
  // Two reviewers measured different internal states mid-failure (empty display
  // list vs. a populated one with _needsRefresh still true), so treat the exact
  // stranding point as unsettled; the frame dependency itself is what matters and
  // is what dropping the prop removes. Nothing about a chart's content gates this,
  // so every chart in the repo drops it.
  return (
    <ReactEChartsCore
      echarts={echarts}
      option={option}
      notMerge={true}
      style={{ height: 350, width: '100%' }}
    />
  );
}
