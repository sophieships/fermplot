import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { BarSeriesOption } from 'echarts/charts';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  bucketActivityByDay,
  buildUsageChartOption,
  formatUsageTooltip,
  type UsageBucket,
  UsageChart,
  type UsageChartOption,
} from '../usage-chart';

const DAYS = ['2026-08-14', '2026-08-15'];
const INGESTION_TIMESTAMPS = [
  '2026-08-15T10:00:00Z',
  '2026-08-15T11:30:00Z',
  '2026-08-01T00:00:00Z',
];
const RUN_TIMESTAMPS = ['2026-08-14T09:00:00Z'];
const BUCKETS: UsageBucket[] = [
  { day: '2026-08-14', ingestions: 0, runs: 1 },
  { day: '2026-08-15', ingestions: 2, runs: 0 },
];

const mocks = vi.hoisted(() => ({
  themeState: { theme: 'system', resolvedTheme: 'light' } as {
    theme: string;
    resolvedTheme?: string;
  },
  usage: {
    days: [] as string[],
    ingestionTimestamps: [] as string[],
    runTimestamps: [] as string[],
    isLoading: false,
    isError: false,
    error: null as unknown,
    refetch: vi.fn(),
  },
  renderedOptions: [] as UsageChartOption[],
}));

vi.mock('next-themes', () => ({ useTheme: () => mocks.themeState }));

vi.mock('@/features/dashboard/hooks/use-dashboard-data', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/dashboard/hooks/use-dashboard-data')>()),
  useDashboardUsage: () => mocks.usage,
}));

// Standing in for the chart keeps the component test off happy-dom's unpaintable
// canvas and exposes the option the component actually hands ECharts.
vi.mock('echarts-for-react/lib/core', () => ({
  default: ({ option }: { option: UsageChartOption }) => {
    mocks.renderedOptions.push(option);
    return <div data-testid="usage-chart" />;
  },
}));

// These tests only prove anything while vitest gives each file its own module
// registry: echarts.use() is process-wide, and several other chart modules
// register supersets of what usage-chart.tsx does. Setting `isolate: false` or
// sharing a pool in vitest.config.ts would make every assertion below vacuous.
//
// SVG rather than canvas because happy-dom cannot paint a 2d context.
echarts.use([SVGRenderer]);

const charts: echarts.ECharts[] = [];
const containers: HTMLElement[] = [];

beforeEach(() => {
  mocks.usage = {
    days: DAYS,
    ingestionTimestamps: INGESTION_TIMESTAMPS,
    runTimestamps: RUN_TIMESTAMPS,
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  };
});

afterEach(() => {
  for (const chart of charts.splice(0)) chart.dispose();
  for (const container of containers.splice(0)) container.remove();
  mocks.renderedOptions.length = 0;
  vi.restoreAllMocks();
});

function renderUsageChart(theme: string, resolvedTheme?: string): UsageChartOption {
  mocks.themeState = { theme, resolvedTheme };
  mocks.usage = {
    days: DAYS,
    ingestionTimestamps: INGESTION_TIMESTAMPS,
    runTimestamps: RUN_TIMESTAMPS,
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  };
  render(<UsageChart />);

  const option = mocks.renderedOptions.at(-1);
  if (!option) throw new Error('UsageChart never handed an option to ECharts');
  return option;
}

function newContainer(): HTMLElement {
  const container = document.createElement('div');
  document.body.appendChild(container);
  containers.push(container);
  return container;
}

/**
 * ECharts reports each missing module once per process and never resets, so the
 * first render in this file is the only one that can observe the diagnostic.
 * Every render that reaches ECharts must go through this helper or that first one goes
 * unchecked. The component renders above are exempt only because the chart is mocked.
 */
function renderExpectingNoMissingModules(isDark: boolean): HTMLElement {
  const errors: string[] = [];
  const spy = vi.spyOn(console, 'error').mockImplementation((...args: unknown[]) => {
    errors.push(args.join(' '));
  });

  const container = newContainer();
  try {
    const chart = echarts.init(container, undefined, {
      renderer: 'svg',
      width: 600,
      height: 350,
    });
    charts.push(chart);
    chart.setOption({ ...buildUsageChartOption(isDark, BUCKETS), animation: false });
  } finally {
    spy.mockRestore();
  }

  expect(errors).toEqual([]);
  return container;
}

describe('bucketActivityByDay', () => {
  it('counts each timestamp into its UTC day and leaves empty days at zero', () => {
    expect(bucketActivityByDay(DAYS, INGESTION_TIMESTAMPS, RUN_TIMESTAMPS)).toEqual(BUCKETS);
  });

  it('files an offset timestamp under its UTC day, not its local one', () => {
    expect(bucketActivityByDay(DAYS, ['2026-08-15T01:00:00+02:00'], [])).toEqual([
      { day: '2026-08-14', ingestions: 1, runs: 0 },
      { day: '2026-08-15', ingestions: 0, runs: 0 },
    ]);
  });

  it('drops a timestamp it cannot parse instead of throwing', () => {
    expect(bucketActivityByDay(DAYS, ['not a date'], RUN_TIMESTAMPS)).toEqual([
      { day: '2026-08-14', ingestions: 0, runs: 1 },
      { day: '2026-08-15', ingestions: 0, runs: 0 },
    ]);
  });

  it('keeps a bucket per requested day even with nothing to count', () => {
    expect(bucketActivityByDay(DAYS, [], [])).toEqual([
      { day: '2026-08-14', ingestions: 0, runs: 0 },
      { day: '2026-08-15', ingestions: 0, runs: 0 },
    ]);
  });
});

describe('UsageChart states', () => {
  it('titles the card with the window it plots', () => {
    renderUsageChart('light', 'light');

    expect(screen.getByText('Activity, last 14 days')).toBeInTheDocument();
  });

  it('renders a skeleton instead of an empty chart while the sources load', () => {
    mocks.usage = { ...mocks.usage, days: DAYS, isLoading: true };
    const { container } = render(<UsageChart />);

    expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(1);
    expect(screen.queryByTestId('usage-chart')).toBeNull();
  });

  it('offers a retry instead of a chart of zeros when the sources fail', async () => {
    const refetch = vi.fn();
    mocks.usage = {
      ...mocks.usage,
      days: DAYS,
      isError: true,
      error: new Error('Usage unreachable'),
      refetch,
    };
    render(<UsageChart />);

    expect(screen.getByText('Usage unreachable')).toBeInTheDocument();
    expect(screen.queryByTestId('usage-chart')).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });
});

describe('UsageChart ECharts registration', () => {
  // An unregistered series still reaches the model, it just never draws, so the
  // rendered markup -- not the option -- is what proves the module is installed.
  it.each([false, true])('draws every series the option declares (isDark=%s)', (isDark) => {
    const container = renderExpectingNoMissingModules(isDark);
    const series = buildUsageChartOption(isDark, BUCKETS).series as BarSeriesOption[];

    for (const entry of series) {
      const color = entry.itemStyle?.color;
      expect(container.querySelectorAll(`path[fill="${color}"]`).length).toBeGreaterThan(0);
    }
  });

  it('installs every component the option configures', () => {
    const container = renderExpectingNoMissingModules(false);
    const option = echarts.getInstanceByDom(container)?.getOption() as
      | Record<string, unknown[]>
      | undefined;

    expect(option?.grid).toHaveLength(1);
    expect(option?.tooltip).toHaveLength(1);
    expect(option?.legend).toHaveLength(1);
  });

  // The renderer is the one module the SVG-based tests above cannot exercise, and
  // losing it breaks the browser build at init rather than degrading the chart.
  // zrender quietly falls back to any other registered painter -- this file
  // registers SVG -- so assert the painter, not that init survived.
  it('registers the canvas renderer the browser build uses', () => {
    const chart = echarts.init(newContainer(), undefined, { width: 600, height: 350 });
    charts.push(chart);

    expect(chart.getZr().painter.type).toBe('canvas');
  });
});

describe('UsageChart option', () => {
  it('plots the bucketed counts against their UTC days', () => {
    const option = buildUsageChartOption(false, BUCKETS);
    const series = option.series as BarSeriesOption[];

    expect(option.xAxis).toMatchObject({ data: ['Aug 14', 'Aug 15'] });
    expect(series.map((entry) => entry.name)).toEqual(['Runs', 'Ingestions']);
    expect(series.map((entry) => entry.data)).toEqual([
      [1, 0],
      [0, 2],
    ]);
  });

  it('draws side-by-side bars, not an interpolated stack', () => {
    // Ten events on a single day were drawn as a smooth stacked area, which read as a
    // bell curve spanning the whole window. Daily counts are discrete, so they get bars,
    // and they are not stacked: the card answers "how many runs, how many ingestions",
    // not "what do the two add up to".
    const series = buildUsageChartOption(false, BUCKETS).series as BarSeriesOption[];

    expect(series.map((entry) => entry.itemStyle?.color)).toEqual(['#3b82f6', '#0d9f74']);
    for (const entry of series) {
      expect(entry.type).toBe('bar');
      expect(entry.stack).toBeUndefined();
    }
  });

  it('labels both series with a legend', () => {
    // Two series carried by colour alone is the accessibility failure the audit found.
    const option = buildUsageChartOption(false, BUCKETS);

    expect(option.legend).toBeDefined();
    expect((option.series as BarSeriesOption[]).map((entry) => entry.name)).toEqual([
      'Runs',
      'Ingestions',
    ]);
  });

  it('steps the count axis in whole events', () => {
    expect(buildUsageChartOption(false, BUCKETS).yAxis).toMatchObject({ minInterval: 1 });
  });

  it('ends the axis on the last day it plots', () => {
    // The categories are exactly the days handed in, and `utcDayKeys` ends on today, so
    // there is no room for a tick past the window.
    expect(buildUsageChartOption(false, BUCKETS).xAxis).toMatchObject({
      data: ['Aug 14', 'Aug 15'],
    });
  });

  it('triggers the tooltip on the axis and footnotes the sampling cap on both series', () => {
    expect(buildUsageChartOption(false, BUCKETS).tooltip).toEqual({
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: formatUsageTooltip,
    });

    const tooltip = formatUsageTooltip([
      { name: 'Aug 14', marker: '<i></i>', seriesName: 'Runs', value: 1 },
      { name: 'Aug 14', marker: '<i></i>', seriesName: 'Ingestions', value: 0 },
    ]);

    expect(tooltip).toContain('Runs: 1');
    expect(tooltip).toContain('Ingestions: 0');
    expect(tooltip).toContain('Aug 14');
    expect(tooltip).toContain('Counted from the 200 most recent runs and ingestion jobs');
  });

  it('inverts axis and split colours between themes', () => {
    const light = buildUsageChartOption(false, BUCKETS);
    const dark = buildUsageChartOption(true, BUCKETS);

    expect(light.xAxis).toMatchObject({ axisLine: { lineStyle: { color: '#333' } } });
    expect(dark.xAxis).toMatchObject({ axisLine: { lineStyle: { color: '#ccc' } } });
    expect(light.yAxis).toMatchObject({ splitLine: { lineStyle: { color: '#eee' } } });
    expect(dark.yAxis).toMatchObject({ splitLine: { lineStyle: { color: '#333' } } });
  });

  // The default theme is 'system', so `theme` never reads 'dark' for anyone who
  // never picked one -- only resolvedTheme carries the OS preference (#445).
  it.each([
    ['system', 'dark', true],
    ['system', 'light', false],
    ['dark', 'dark', true],
    ['light', 'light', false],
  ])('follows resolvedTheme when theme is %s and it resolves to %s', (theme, resolved, isDark) => {
    expect(renderUsageChart(theme, resolved)).toEqual(buildUsageChartOption(isDark, BUCKETS));
  });

  // next-themes has no resolution to report until it mounts; the siblings ride out
  // that first render as light rather than guarding it, and so does this one.
  it('falls back to light while resolvedTheme is still undefined', () => {
    expect(renderUsageChart('system', undefined)).toEqual(buildUsageChartOption(false, BUCKETS));
  });
});
