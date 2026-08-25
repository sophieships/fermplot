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

// A module missing here is reported only when NODE_ENV !== 'production'.
echarts.use([BarChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer]);

/** Narrows series to the registered charts; component keys stay open, so see the test. */
export type UsageChartOption = echarts.ComposeOption<
  GridComponentOption | BarSeriesOption | LegendComponentOption | TooltipComponentOption
>;

/**
 * One UTC calendar day (`YYYY-MM-DD`) of the chart with the counts plotted on it.
 *
 * The API aggregates these; nothing here re-buckets timestamps (#534).
 */
export type UsageBucket = ActivityDay;

/**
 * Two categorical slots, `--chart-1` and `--chart-2`.
 *
 * The palette they come from is validated as a whole for the lightness band,
 * the chroma floor, CVD separation and 3:1 contrast (see the block beside the
 * tokens in `globals.css`), and adjacent slots are the pair that guarantee is
 * strongest for.
 */
const RUNS_SLOT = 0;
const INGESTIONS_SLOT = 1;

const DAY_LABEL = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: '2-digit',
  timeZone: 'UTC',
});

/**
 * The fields this tooltip reads; ECharts hands over a superset of them. Every value is
 * chart-internal — a formatted axis label and one of the two series names — so they go into
 * the HTML unescaped; escape them if a series is ever named from workspace data.
 */
export interface UsageTooltipEntry {
  name?: string;
  // A string in the default HTML render mode, a rich-text descriptor otherwise.
  marker?: unknown;
  seriesName?: string;
  value?: unknown;
}

/** Axis tooltip: the day, then one row per series. */
export function formatUsageTooltip(params: UsageTooltipEntry | UsageTooltipEntry[]): string {
  const entries = Array.isArray(params) ? params : [params];
  // On a category axis every entry carries the axis label as `name`.
  const header = entries[0]?.name ?? '';
  const rows = entries.map((entry) => {
    const marker = typeof entry.marker === 'string' ? entry.marker : '';
    return `${marker}${entry.seriesName ?? ''}: ${String(entry.value)}`;
  });
  return [header, ...rows].join('<br/>');
}

/**
 * One series of daily counts.
 *
 * Bars, not a smoothed stacked area. The counts are whole events on discrete calendar
 * days, and interpolating between them drew ten events that all happened on one day as a
 * bell curve rolling across two weeks — a shape the data never had. Side by side rather
 * than stacked, because the question the card answers is how many runs and how many
 * ingestions, not what the two add up to.
 */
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
    // Rule 1: whole events on discrete days do not grow out of the axis.
    animation: CHART_ANIMATION,
    // Two series, so a legend is not optional: identity was carried by colour alone.
    legend: {
      bottom: 0,
      icon: 'roundRect',
      itemHeight: 8,
      itemWidth: 12,
      // Text tokens, not the series colour -- the swatch beside each label carries identity.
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
      // The bars occupy the categories rather than sitting on the ticks between them, and
      // the last category is today: the axis never runs past the window it plots.
      boundaryGap: true,
      data: buckets.map((bucket) => DAY_LABEL.format(new Date(`${bucket.day}T00:00:00Z`))),
      axisLine: { lineStyle: { color: axisColor } },
      axisTick: { alignWithLabel: true },
    },
    yAxis: {
      type: 'value',
      // Whole events: without a floor on the step, a day with one run is labelled 0.2,
      // 0.4, 0.6 up the axis.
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
