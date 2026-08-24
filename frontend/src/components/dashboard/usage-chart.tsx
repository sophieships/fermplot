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
import { useTheme } from 'next-themes';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import {
  USAGE_SAMPLE_CAP,
  USAGE_WINDOW_DAYS,
  useDashboardUsage,
} from '@/features/dashboard/hooks/use-dashboard-data';
import { getApiErrorMessage } from '@/lib/error-utils';

// A module missing here is reported only when NODE_ENV !== 'production'.
echarts.use([BarChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer]);

/** Narrows series to the registered charts; component keys stay open, so see the test. */
export type UsageChartOption = echarts.ComposeOption<
  GridComponentOption | BarSeriesOption | LegendComponentOption | TooltipComponentOption
>;

/** One UTC calendar day (`YYYY-MM-DD`) of the chart with the counts plotted on it. */
export interface UsageBucket {
  day: string;
  ingestions: number;
  runs: number;
}

// Both series are capped at one page and both lists come back newest first, so a workspace
// with more rows than the cap inside the window under-counts its oldest days.
const CAP_NOTE = `Counted from the ${USAGE_SAMPLE_CAP} most recent runs and ingestion jobs`;

// Two categorical slots, checked against the light and dark chart surfaces for the
// lightness band, the chroma floor, CVD separation and 3:1 contrast. The green moved from
// #10b981, which sat under 3:1 on a light surface and above the dark band.
const SERIES_COLORS = {
  runs: '#3b82f6',
  ingestions: '#0d9f74',
};

const DAY_LABEL = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: '2-digit',
  timeZone: 'UTC',
});

// Parsed rather than sliced off the string: the API may serialize `created_at` with a
// non-UTC offset, which would file the row a day away from the UTC days `days` names.
function utcDayOf(timestamp: string): string | null {
  const time = Date.parse(timestamp);
  return Number.isNaN(time) ? null : new Date(time).toISOString().slice(0, 10);
}

/** Counts each timestamp into its UTC calendar day; anything outside `days` is dropped. */
export function bucketActivityByDay(
  days: string[],
  ingestionTimestamps: string[],
  runTimestamps: string[]
): UsageBucket[] {
  const buckets = days.map((day) => ({ day, ingestions: 0, runs: 0 }));
  const byDay = new Map(buckets.map((bucket) => [bucket.day, bucket]));

  for (const timestamp of ingestionTimestamps) {
    const bucket = byDay.get(utcDayOf(timestamp) ?? '');
    if (bucket) bucket.ingestions += 1;
  }
  for (const timestamp of runTimestamps) {
    const bucket = byDay.get(utcDayOf(timestamp) ?? '');
    if (bucket) bucket.runs += 1;
  }

  return buckets;
}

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

/** Axis tooltip: one row per series, then the note about what the runs series can see. */
export function formatUsageTooltip(params: UsageTooltipEntry | UsageTooltipEntry[]): string {
  const entries = Array.isArray(params) ? params : [params];
  // On a category axis every entry carries the axis label as `name`.
  const header = entries[0]?.name ?? '';
  const rows = entries.map((entry) => {
    const marker = typeof entry.marker === 'string' ? entry.marker : '';
    return `${marker}${entry.seriesName ?? ''}: ${String(entry.value)}`;
  });
  return [header, ...rows, `<span style="opacity:0.6">${CAP_NOTE}</span>`].join('<br/>');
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

export function buildUsageChartOption(isDark: boolean, buckets: UsageBucket[]): UsageChartOption {
  const axisColor = isDark ? '#ccc' : '#333';
  const splitColor = isDark ? '#333' : '#eee';

  return {
    // Two series, so a legend is not optional: identity was carried by colour alone.
    legend: {
      bottom: 0,
      icon: 'roundRect',
      itemHeight: 8,
      itemWidth: 12,
      // Text tokens, not the series colour -- the swatch beside each label carries identity.
      textStyle: { color: axisColor },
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
        SERIES_COLORS.runs
      ),
      createBarSeries(
        'Ingestions',
        buckets.map((bucket) => bucket.ingestions),
        SERIES_COLORS.ingestions
      ),
    ],
  };
}

export function UsageChart(): React.ReactElement {
  const { resolvedTheme } = useTheme();
  const { days, ingestionTimestamps, runTimestamps, isLoading, isError, error, refetch } =
    useDashboardUsage();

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
        option={buildUsageChartOption(
          resolvedTheme === 'dark',
          bucketActivityByDay(days, ingestionTimestamps, runTimestamps)
        )}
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
