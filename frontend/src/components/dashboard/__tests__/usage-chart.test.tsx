import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { BarSeriesOption } from 'echarts/charts';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  TEST_CHART_THEME,
  TEST_DARK_CHART_THEME,
} from '@/components/charts/__tests__/fixtures/chart-theme';
import { readChartTheme } from '@/lib/chart-theme';
import {
  buildUsageChartOption,
  formatUsageTooltip,
  type UsageBucket,
  UsageChart,
  type UsageChartOption,
} from '../usage-chart';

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
    buckets: [] as UsageBucket[],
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

// Mocked: happy-dom cannot paint a canvas, and the mock exposes the option handed to ECharts.
vi.mock('echarts-for-react/lib/core', () => ({
  default: ({ option }: { option: UsageChartOption }) => {
    mocks.renderedOptions.push(option);
    return <div data-testid="usage-chart" />;
  },
}));

// echarts.use() is process-wide and other chart modules register supersets, so these
// assertions only hold while vitest isolates module registries (`isolate: false` would
// make them vacuous). SVG: happy-dom cannot paint a 2d context.
echarts.use([SVGRenderer]);

const charts: echarts.ECharts[] = [];
const containers: HTMLElement[] = [];

beforeEach(() => {
  mocks.usage = {
    buckets: BUCKETS,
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
    buckets: BUCKETS,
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

// ECharts reports each missing module once per process, so the first render is the only
// one that can observe it: every render that reaches ECharts must go through this helper.
function renderExpectingNoMissingModules(theme = TEST_CHART_THEME): HTMLElement {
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
    chart.setOption({ ...buildUsageChartOption(theme, BUCKETS), animation: false });
  } finally {
    spy.mockRestore();
  }

  expect(errors).toEqual([]);
  return container;
}

describe('UsageChart states', () => {
  it('titles the card with the window it plots', () => {
    renderUsageChart('light', 'light');

    expect(screen.getByText('Activity per day, last 14 days (UTC)')).toBeInTheDocument();
  });

  it('renders a skeleton instead of an empty chart while the sources load', () => {
    mocks.usage = { ...mocks.usage, isLoading: true };
    const { container } = render(<UsageChart />);

    expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(1);
    expect(screen.queryByTestId('usage-chart')).toBeNull();
  });

  it('offers a retry instead of a chart of zeros when the sources fail', async () => {
    const refetch = vi.fn();
    mocks.usage = {
      ...mocks.usage,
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
  // An unregistered series still reaches the model; only the rendered markup proves it draws.
  it.each([
    ['the light theme', TEST_CHART_THEME],
    ['the dark theme', TEST_DARK_CHART_THEME],
  ])('draws every series the option declares in %s', (_name, theme) => {
    const container = renderExpectingNoMissingModules(theme);
    const series = buildUsageChartOption(theme, BUCKETS).series as BarSeriesOption[];

    for (const entry of series) {
      const color = entry.itemStyle?.color;
      expect(container.querySelectorAll(`path[fill="${color}"]`).length).toBeGreaterThan(0);
    }
  });

  it('installs every component the option configures', () => {
    const container = renderExpectingNoMissingModules();
    const option = echarts.getInstanceByDom(container)?.getOption() as
      | Record<string, unknown[]>
      | undefined;

    expect(option?.grid).toHaveLength(1);
    expect(option?.tooltip).toHaveLength(1);
    expect(option?.legend).toHaveLength(1);
  });

  // zrender falls back to any registered painter (this file registers SVG), so assert the
  // painter, not that init survived.
  it('registers the canvas renderer the browser build uses', () => {
    const chart = echarts.init(newContainer(), undefined, { width: 600, height: 350 });
    charts.push(chart);

    expect(chart.getZr().painter.type).toBe('canvas');
  });
});

describe('UsageChart option', () => {
  it('plots the bucketed counts against their UTC days', () => {
    const option = buildUsageChartOption(TEST_CHART_THEME, BUCKETS);
    const series = option.series as BarSeriesOption[];

    expect(option.xAxis).toMatchObject({ data: ['Aug 14', 'Aug 15'] });
    expect(series.map((entry) => entry.name)).toEqual(['Runs', 'Ingestions']);
    expect(series.map((entry) => entry.data)).toEqual([
      [1, 0],
      [0, 2],
    ]);
  });

  it('draws side-by-side bars, not an interpolated stack', () => {
    const series = buildUsageChartOption(TEST_CHART_THEME, BUCKETS).series as BarSeriesOption[];

    expect(series.map((entry) => entry.itemStyle?.color)).toEqual(
      TEST_CHART_THEME.series.slice(0, 2)
    );
    for (const entry of series) {
      expect(entry.type).toBe('bar');
      expect(entry.stack).toBeUndefined();
    }
  });

  it('labels both series with a legend', () => {
    const option = buildUsageChartOption(TEST_CHART_THEME, BUCKETS);

    expect(option.legend).toBeDefined();
    expect((option.series as BarSeriesOption[]).map((entry) => entry.name)).toEqual([
      'Runs',
      'Ingestions',
    ]);
  });

  it('steps the count axis in whole events', () => {
    expect(buildUsageChartOption(TEST_CHART_THEME, BUCKETS).yAxis).toMatchObject({
      minInterval: 1,
    });
  });

  it('ends the axis on the last day it plots', () => {
    expect(buildUsageChartOption(TEST_CHART_THEME, BUCKETS).xAxis).toMatchObject({
      data: ['Aug 14', 'Aug 15'],
    });
  });

  it('plots the aggregate the API returned without re-bucketing it', () => {
    // Counting raw timestamps here capped a busy day at the 200-row page (#534).
    const option = buildUsageChartOption(TEST_CHART_THEME, [
      { day: '2026-08-24', ingestions: 619, runs: 609 },
    ]);

    expect((option.series as BarSeriesOption[]).map((entry) => entry.data)).toEqual([[609], [619]]);
  });

  it('hands ECharts the buckets the hook supplies', () => {
    expect(renderUsageChart('light', 'light')).toEqual(
      buildUsageChartOption(readChartTheme(), BUCKETS)
    );
  });

  it('triggers the tooltip on the axis and names both series', () => {
    expect(buildUsageChartOption(TEST_CHART_THEME, BUCKETS).tooltip).toEqual({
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
    expect(tooltip).not.toContain('most recent');
  });

  it('takes its axis and split colours from the theme it is handed', () => {
    const light = buildUsageChartOption(TEST_CHART_THEME, BUCKETS);
    const dark = buildUsageChartOption(TEST_DARK_CHART_THEME, BUCKETS);

    expect(light.xAxis).toMatchObject({
      axisLine: { lineStyle: { color: TEST_CHART_THEME.axis } },
    });
    expect(dark.xAxis).toMatchObject({
      axisLine: { lineStyle: { color: TEST_DARK_CHART_THEME.axis } },
    });
    expect(light.yAxis).toMatchObject({
      splitLine: { lineStyle: { color: TEST_CHART_THEME.grid } },
    });
    expect(dark.yAxis).toMatchObject({
      splitLine: { lineStyle: { color: TEST_DARK_CHART_THEME.grid } },
    });
  });

  it('never animates the bars', () => {
    expect(buildUsageChartOption(TEST_CHART_THEME, BUCKETS).animation).toBe(false);
  });

  // `theme` never reads 'dark' under the default 'system'; only resolvedTheme does (#445).
  it.each([
    ['system', 'dark'],
    ['system', 'light'],
    ['dark', 'dark'],
    ['light', 'light'],
    ['system', undefined],
  ])('reads the tokens for the resolved theme (theme=%s, resolved=%s)', (theme, resolved) => {
    document.documentElement.style.setProperty('--chart-axis', 'rebeccapurple');
    try {
      const option = renderUsageChart(theme, resolved);

      expect(option).toEqual(buildUsageChartOption(readChartTheme(), BUCKETS));
      expect(option.xAxis).toMatchObject({
        axisLine: { lineStyle: { color: 'rebeccapurple' } },
      });
    } finally {
      document.documentElement.style.removeProperty('--chart-axis');
    }
  });
});
