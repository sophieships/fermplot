'use client';

import { LineChart, type LineSeriesOption } from 'echarts/charts';
import {
  GridComponent,
  type GridComponentOption,
  TooltipComponent,
  type TooltipComponentOption,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useTheme } from 'next-themes';

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

// ECharts reports a missing installer only when NODE_ENV !== 'production', so an
// option feature added without its module renders blank in prod with no signal.
echarts.use([LineChart, GridComponent, TooltipComponent, CanvasRenderer]);

/** Narrowed to the registered modules so an unregistered feature fails to compile. */
export type UsageChartOption = echarts.ComposeOption<
  GridComponentOption | LineSeriesOption | TooltipComponentOption
>;

const CHART_DATA = {
  days: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
  runs: [3, 5, 2, 8, 6, 4, 7],
  uploads: [5, 8, 6, 12, 9, 7, 10],
};

const SERIES_COLORS = {
  runs: '#3b82f6',
  uploads: '#10b981',
};

function createLineSeries(name: string, data: number[], color: string): LineSeriesOption {
  return {
    name,
    type: 'line',
    stack: 'Total',
    smooth: true,
    data,
    itemStyle: { color },
    areaStyle: { color, opacity: 0.2 },
  };
}

export function buildUsageChartOption(isDark: boolean): UsageChartOption {
  const axisColor = isDark ? '#ccc' : '#333';
  const splitColor = isDark ? '#333' : '#eee';

  return {
    tooltip: { trigger: 'axis' },
    grid: {
      left: '3%',
      right: '4%',
      bottom: '3%',
      containLabel: true,
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: CHART_DATA.days,
      axisLine: { lineStyle: { color: axisColor } },
    },
    yAxis: {
      type: 'value',
      axisLine: { lineStyle: { color: axisColor } },
      splitLine: { lineStyle: { color: splitColor } },
    },
    series: [
      createLineSeries('Runs', CHART_DATA.runs, SERIES_COLORS.runs),
      createLineSeries('Uploads', CHART_DATA.uploads, SERIES_COLORS.uploads),
    ],
  };
}

export function UsageChart(): React.ReactElement {
  // FIXME: siblings read resolvedTheme; `theme` is 'system' for anyone who never
  // picked one, so dark mode misses here. Left alone to keep this bundle-size
  // change at visual parity -- needs its own issue.
  const { theme } = useTheme();
  const option = buildUsageChartOption(theme === 'dark');

  return (
    <Card className="col-span-full lg:col-span-4">
      <CardHeader>
        <CardTitle>Sample Usage</CardTitle>
        <CardDescription>
          Illustrative weekly runs and uploads until dashboard metrics are promoted
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ReactEChartsCore
          echarts={echarts}
          option={option}
          style={{ height: '350px', width: '100%' }}
        />
      </CardContent>
    </Card>
  );
}
