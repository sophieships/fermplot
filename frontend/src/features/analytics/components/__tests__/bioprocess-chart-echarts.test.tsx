import { render } from '@testing-library/react';
import type { BarSeriesOption } from 'echarts/charts';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { BioprocessRow } from '@/app/(dashboard)/analytics/demo-data/types';
import {
  type BioprocessChartOption,
  buildBioprocessChartOption,
  Chart,
} from '../bioprocess-chart-echarts';

const mocks = vi.hoisted(() => ({
  chartProps: [] as Record<string, unknown>[],
}));

vi.mock('next-themes', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }));

// Standing in for the chart keeps the component test off happy-dom's unpaintable
// canvas and exposes the props the component hands echarts-for-react.
vi.mock('echarts-for-react/lib/core', () => ({
  default: (props: Record<string, unknown>) => {
    mocks.chartProps.push(props);
    return <div data-testid="bioprocess-chart" />;
  },
}));

// These tests only prove anything while vitest gives each file its own module
// registry: echarts.use() is process-wide, and several other chart modules
// register supersets of what bioprocess-chart-echarts.tsx does. Setting
// `isolate: false` or sharing a pool in vitest.config.ts would make every
// assertion below vacuous.
//
// SVG rather than canvas because happy-dom cannot paint a 2d context.
echarts.use([SVGRenderer]);

const ROWS: BioprocessRow[] = [
  {
    id: 'bp001',
    batchId: 'F2023-001',
    startTime: '2023-01-10T08:00:00Z',
    endTime: '2023-01-15T16:30:00Z',
    initialSubstrateConcentration: 20.5,
    finalProductYield: 5.2,
    peakCellDensity: 65.3,
    status: 'Completed',
    scale: 'Lab (5L)',
  },
  {
    id: 'bp002',
    batchId: 'F2023-002',
    startTime: '2023-01-12T10:00:00Z',
    endTime: '2023-01-18T20:00:00Z',
    initialSubstrateConcentration: 22.1,
    finalProductYield: 5.8,
    peakCellDensity: 68.9,
    status: 'Completed',
    scale: 'Lab (5L)',
  },
  {
    id: 'bp003',
    batchId: 'P2023-001',
    startTime: '2023-02-01T09:00:00Z',
    endTime: '2023-02-08T18:00:00Z',
    initialSubstrateConcentration: 25,
    finalProductYield: 6.1,
    peakCellDensity: 70.2,
    status: 'In Progress',
    scale: 'Pilot (50L)',
  },
];

const charts: echarts.ECharts[] = [];
const containers: HTMLElement[] = [];

afterEach(() => {
  for (const chart of charts.splice(0)) chart.dispose();
  for (const container of containers.splice(0)) container.remove();
  mocks.chartProps.length = 0;
  vi.restoreAllMocks();
});

function newContainer(): HTMLElement {
  const container = document.createElement('div');
  document.body.appendChild(container);
  containers.push(container);
  return container;
}

/**
 * ECharts reports each missing module once per process and never resets, so the
 * first render in this file is the only one that can observe the diagnostic.
 * Every render here must go through this helper or that first one goes unchecked.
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
      width: 800,
      height: 350,
    });
    charts.push(chart);
    chart.setOption({ ...buildBioprocessChartOption(ROWS, isDark), animation: false });
  } finally {
    spy.mockRestore();
  }

  expect(errors).toEqual([]);
  return container;
}

function seriesOf(isDark: boolean): BarSeriesOption[] {
  return buildBioprocessChartOption(ROWS, isDark).series as BarSeriesOption[];
}

// zrender draws a bar as `M x y l w 0 l 0 -h l -w 0 Z`; the legend swatch shares the
// series colour but is a rounded rect, so matching the shape keeps it out and makes
// the returned length a count of painted bars.
const BAR_PATH = /^M[-\d.]+ [-\d.]+l[-\d.]+ 0l0 ([-\d.]+)l/;

function paintedBarHeights(container: HTMLElement, color: string | undefined): number[] {
  return [...container.querySelectorAll(`path[fill="${color}"]`)]
    .map((bar) => (bar.getAttribute('d') ?? '').match(BAR_PATH)?.[1])
    .filter((height): height is string => height !== undefined)
    .map((height) => Math.abs(Number(height)));
}

describe('bioprocess chart option', () => {
  it('maps every row onto three numeric bar series', () => {
    const series = seriesOf(false);

    expect(series.map((entry) => entry.name)).toEqual([
      'Initial Substrate (g/L)',
      'Final Yield (g/L)',
      'Peak Cell Density (OD600)',
    ]);
    expect(series.map((entry) => entry.data)).toEqual([
      [20.5, 22.1, 25],
      [5.2, 5.8, 6.1],
      [65.3, 68.9, 70.2],
    ]);
    for (const entry of series) {
      expect(entry.type).toBe('bar');
      expect(entry.data).toHaveLength(ROWS.length);
      for (const value of entry.data as unknown[]) expect(typeof value).toBe('number');
    }
  });

  it('labels the category axis with every batch id', () => {
    const [xAxis] = buildBioprocessChartOption(ROWS, false).xAxis as [{ data: string[] }];

    expect(xAxis.data).toEqual(['F2023-001', 'F2023-002', 'P2023-001']);
  });

  it('names every series the legend lists', () => {
    const option = buildBioprocessChartOption(ROWS, false);
    const legend = option.legend as { data: string[] };

    expect(legend.data).toEqual(seriesOf(false).map((entry) => entry.name));
  });

  it('inverts the palette between themes', () => {
    expect(seriesOf(false).map((entry) => entry.itemStyle?.color)).toEqual([
      '#2563eb',
      '#22c55e',
      '#f59e42',
    ]);
    expect(seriesOf(true).map((entry) => entry.itemStyle?.color)).toEqual([
      '#60a5fa',
      '#34d399',
      '#fbbf24',
    ]);
  });
});

describe('bioprocess chart rendering', () => {
  // #449: the bars reached the model -- the y-axis scaled to them -- but nothing
  // was painted. Only the rendered markup can tell those two states apart, so
  // assert on the SVG rather than on the option.
  it.each([
    false,
    true,
  ])('paints one full-height bar per row for every series (isDark=%s)', (isDark) => {
    const container = renderExpectingNoMissingModules(isDark);

    for (const entry of seriesOf(isDark)) {
      const heights = paintedBarHeights(container, entry.itemStyle?.color as string | undefined);

      expect(heights).toHaveLength(ROWS.length);
      for (const height of heights) expect(height).toBeGreaterThan(0);
    }
  });

  it('scales bar heights to the values they carry', () => {
    const container = renderExpectingNoMissingModules(false);
    const [substrate, productYield] = seriesOf(false);
    const substrateHeights = paintedBarHeights(container, substrate?.itemStyle?.color as string);
    const yieldHeights = paintedBarHeights(container, productYield?.itemStyle?.color as string);

    // Without this the loop below iterates an empty array and passes while no bars
    // exist at all, which is precisely the state #449 left the chart in.
    expect(substrateHeights).toHaveLength(ROWS.length);
    expect(yieldHeights).toHaveLength(ROWS.length);

    // Substrate runs ~20-25 g/L against a yield of ~5-6, so every substrate bar
    // must out-tower its neighbour; equal heights would mean nothing was scaled.
    for (const [index, height] of substrateHeights.entries()) {
      expect(height).toBeGreaterThan(yieldHeights[index] ?? 0);
    }
  });

  it('installs every component the option configures', () => {
    const container = renderExpectingNoMissingModules(false);
    const option = echarts.getInstanceByDom(container)?.getOption() as
      | Record<string, unknown[]>
      | undefined;

    expect(option?.grid).toHaveLength(1);
    expect(option?.legend).toHaveLength(1);
    expect(option?.toolbox).toHaveLength(1);
    expect(option?.tooltip).toHaveLength(1);
  });

  // #449's root cause: lazyUpdate defers the render off setOption onto a frame that
  // has to arrive and complete, and when it does not the series never reach the
  // canvas. Nothing observable in the option or in an isolated setOption catches it
  // -- only the prop itself. This covers this component; the repo-wide scan in
  // components/charts/__tests__/echarts-render-props.test.ts covers every other.
  it('applies the option eagerly rather than deferring the render pass', () => {
    render(<Chart data={ROWS} />);
    const [props] = mocks.chartProps;

    expect(props?.lazyUpdate).toBeFalsy();
  });

  it('hands the built option straight to echarts', () => {
    render(<Chart data={ROWS} />);
    const [props] = mocks.chartProps;

    expect(props?.option as BioprocessChartOption).toEqual(buildBioprocessChartOption(ROWS, false));
  });

  // The renderer is the one module the SVG-based tests above cannot exercise, and
  // losing it breaks the browser build at init rather than degrading the chart.
  // zrender quietly falls back to any other registered painter -- this file
  // registers SVG -- so assert the painter, not that init survived.
  it('registers the canvas renderer the browser build uses', () => {
    const chart = echarts.init(newContainer(), undefined, { width: 800, height: 350 });
    charts.push(chart);

    expect(chart.getZr().painter.type).toBe('canvas');
  });
});
