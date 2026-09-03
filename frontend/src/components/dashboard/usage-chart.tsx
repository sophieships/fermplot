'use client';

import { BarChart, type BarSeriesOption } from 'echarts/charts';
import {
  GridComponent,
  type GridComponentOption,
  LegendComponent,
  type LegendComponentOption,
  TooltipComponent,
  type TooltipComponentOption,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import ReactEChartsCore from 'echarts-for-react/lib/core';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import {
  USAGE_WINDOW_DAYS,
  useDashboardUsage,
} from '@/features/dashboard/hooks/use-dashboard-data';
import { CHART_ANIMATION } from '@/lib/chart-rules';
import { type ChartTheme, useChartTheme } from '@/lib/chart-theme';
import { getApiErrorMessage } from '@/lib/error-utils';
import type { ActivityDay } from '@/lib/validation/activity.schema';

echarts.use([BarChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer]);

export type UsageChartOption = echarts.ComposeOption<
  GridComponentOption | BarSeriesOption | LegendComponentOption | TooltipComponentOption
>;

/** One UTC calendar day of counts, aggregated by the API (#534). */
export type UsageBucket = ActivityDay;

const RUNS_SLOT = 0;
const INGESTIONS_SLOT = 1;

const DAY_LABEL = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: '2-digit',
  timeZone: 'UTC',
});

/**
 * The tooltip params read here. The values are chart-internal and go into the HTML
 * unescaped; escape them if a series is ever named from workspace data.
 */
export interface UsageTooltipEntry {
  name?: string;
  marker?: unknown;
  seriesName?: string;
  value?: unknown;
}

/** Axis tooltip: the day, then one row per series. */
export function formatUsageTooltip(params: UsageTooltipEntry | UsageTooltipEntry[]): string {
  const entries = Array.isArray(params) ? params : [params];
  const header = entries[0]?.name ?? '';
  const rows = entries.map((entry) => {
    const marker = typeof entry.marker === 'string' ? entry.marker : '';
    return `${marker}${entry.seriesName ?? ''}: ${String(entry.value)}`;
  });
  return [header, ...rows].join('<br/>');
}

/** One series of daily counts, as side-by-side bars. */
function createBarSeries(name: string, data: number[], color: string): BarSeriesOption {
  return {
    name,
    type: 'bar',
    data,
    itemStyle: { color, borderRadius: [3, 3, 0, 0] },
    barMaxWidth: 14,
  };
}

export function buildUsageChartOption(theme: ChartTheme, buckets: UsageBucket[]): UsageChartOption {
  const axisColor = theme.axis;
  const splitColor = theme.grid;

  return {
    animation: CHART_ANIMATION,
    legend: {
      bottom: 0,
      icon: 'roundRect',
      itemHeight: 8,
      itemWidth: 12,
      textStyle: { color: theme.foreground },
    },
    tooltip: {
      trigger: 'axis',
      // The bars are thin; without this the crosshair only fires directly over one.
      axisPointer: { type: 'shadow' },
      formatter: formatUsageTooltip,
    },
    grid: {
      left: '3%',
      right: '4%',
      bottom: 28,
      containLabel: true,
    },
    xAxis: {
      type: 'category',
      boundaryGap: true,
      data: buckets.map((bucket) => DAY_LABEL.format(new Date(`${bucket.day}T00:00:00Z`))),
      axisLine: { lineStyle: { color: axisColor } },
      axisTick: { alignWithLabel: true },
    },
    yAxis: {
      type: 'value',
      // Without a floor on the step, a day with one run is labelled 0.2, 0.4, 0.6.
      minInterval: 1,
      axisLine: { lineStyle: { color: axisColor } },
      splitLine: { lineStyle: { color: splitColor } },
    },
    series: [
      createBarSeries(
        'Runs',
        buckets.map((bucket) => bucket.runs),
        theme.series[RUNS_SLOT]
      ),
      createBarSeries(
        'Ingestions',
        buckets.map((bucket) => bucket.ingestions),
        theme.series[INGESTIONS_SLOT]
      ),
    ],
  };
}

export function UsageChart(): React.ReactElement {
  const theme = useChartTheme();
  const { buckets, isLoading, isError, error, refetch } = useDashboardUsage();

  let body: React.ReactNode;
  if (isError) {
    body = (
      <div className="space-y-3">
        <p className="text-sm font-medium">The activity chart could not load.</p>
        <p className="text-sm text-muted-foreground">{getApiErrorMessage(error)}</p>
        <Button variant="outline" size="sm" onClick={refetch}>
          Try again
        </Button>
      </div>
    );
  } else if (isLoading) {
    body = <Skeleton className="h-[350px] w-full" />;
  } else {
    body = (
      <ReactEChartsCore
        echarts={echarts}
        option={buildUsageChartOption(theme, buckets)}
        style={{ height: '350px', width: '100%' }}
      />
    );
  }

  return (
    <Card className="col-span-full lg:col-span-4">
      <CardHeader>
        <CardTitle>Activity, last {USAGE_WINDOW_DAYS} days</CardTitle>
        <CardDescription>Ingestion jobs and runs created per day, in UTC</CardDescription>
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}
