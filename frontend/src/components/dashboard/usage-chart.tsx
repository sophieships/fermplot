'use client';

import ReactECharts from 'echarts-for-react';
import { useTheme } from 'next-themes';

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

const CHART_DATA = {
  days: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
  runs: [3, 5, 2, 8, 6, 4, 7],
  uploads: [5, 8, 6, 12, 9, 7, 10],
};

const SERIES_COLORS = {
  runs: '#3b82f6',
  uploads: '#10b981',
};

function createLineSeries(name: string, data: number[], color: string): object {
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

export function UsageChart(): React.ReactElement {
  const { theme } = useTheme();
  const isDark = theme === 'dark';
  const axisColor = isDark ? '#ccc' : '#333';
  const splitColor = isDark ? '#333' : '#eee';

  const option = {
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

  return (
    <Card className="col-span-full lg:col-span-4">
      <CardHeader>
        <CardTitle>Sample Usage</CardTitle>
        <CardDescription>
          Illustrative weekly runs and uploads until dashboard metrics are promoted
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ReactECharts option={option} style={{ height: '350px', width: '100%' }} />
      </CardContent>
    </Card>
  );
}
