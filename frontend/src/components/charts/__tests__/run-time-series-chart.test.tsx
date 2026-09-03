import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { RunDataResponse } from '@/lib/validation/runs.schema';

const mocks = vi.hoisted(() => ({
  options: [] as Array<{ grid: { right: number | string } }>,
  styles: [] as Array<Record<string, unknown>>,
  renderProps: [] as Array<{ notMerge?: boolean; lazyUpdate?: boolean }>,
}));

vi.mock('next-themes', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }));

// Mocked: happy-dom cannot paint a canvas, and the mock exposes the option handed to ECharts.
vi.mock('echarts-for-react/lib/core', () => ({
  default: ({
    option,
    style,
    notMerge,
    lazyUpdate,
  }: {
    option: { grid: { right: number | string } };
    style: Record<string, unknown>;
    notMerge?: boolean;
    lazyUpdate?: boolean;
  }) => {
    mocks.options.push(option);
    mocks.styles.push(style);
    mocks.renderProps.push({ notMerge, lazyUpdate });
    return <div data-testid="chart" />;
  },
}));

import { RUN_CHART_HEIGHT_CLASS } from '../run-chart-height';
import { RunTimeSeriesChart } from '../run-time-series-chart';
import { axisLayout } from '../run-time-series-layout';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { fourUnitRun, singleUnitRun } from './fixtures/synthetic-runs';

// The shared setup mocks ResizeObserver as a no-op; this stub hands the callback back.
const callbacks: ResizeObserverCallback[] = [];
const observed: Element[] = [];
let disconnects = 0;

class StubResizeObserver implements ResizeObserver {
  constructor(callback: ResizeObserverCallback) {
    callbacks.push(callback);
  }
  // Recorded: a stub that drops the target lets `observe` be deleted with every test green.
  observe(target: Element) {
    observed.push(target);
  }
  unobserve() {}
  disconnect() {
    disconnects += 1;
  }
}

function reportWidth(width: number): void {
  const callback = callbacks.at(-1);
  if (!callback) throw new Error('the chart never observed its container');
  act(() => {
    callback([{ contentRect: { width } } as ResizeObserverEntry], {} as unknown as ResizeObserver);
  });
}

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', StubResizeObserver);
  callbacks.length = 0;
  observed.length = 0;
  mocks.options.length = 0;
  mocks.styles.length = 0;
  mocks.renderProps.length = 0;
  disconnects = 0;
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function lastHeight(): unknown {
  const style = mocks.styles.at(-1);
  if (!style) throw new Error('the chart never handed a style to ECharts');
  return style.height;
}

function lastGridRight(): number | string {
  const option = mocks.options.at(-1);
  if (!option) throw new Error('the chart never handed an option to ECharts');
  return option.grid.right;
}

const FOUR_UNIT_LAYOUT = defaultAxisAssignment(fourUnitRun.variables);
const SINGLE_UNIT_LAYOUT = defaultAxisAssignment(singleUnitRun.variables);

describe('RunTimeSeriesChart', () => {
  it('shows the empty state instead of a chart when no variable has points', () => {
    const empty: RunDataResponse = {
      ...singleUnitRun,
      variables: singleUnitRun.variables.map((variable) => ({
        ...variable,
        times: [],
        values: [],
      })),
    };
    render(<RunTimeSeriesChart data={empty} layout={defaultAxisAssignment(empty.variables)} />);

    expect(screen.getByText('No data points available for this run.')).toBeDefined();
    expect(screen.queryByTestId('chart')).toBeNull();
  });

  it('lays the multi-axis grid out from the measured width', () => {
    const { container } = render(
      <RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />
    );
    reportWidth(1187);

    expect(observed).toEqual([container.firstChild]);

    expect(lastGridRight()).toBe(axisLayout(1150, [1, 2, 3, 4]).gridRight);
  });

  it('ignores a collapsed container rather than reading it as no room', () => {
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />);
    const before = mocks.options.length;
    reportWidth(0);

    expect(mocks.options.length).toBe(before);
    expect(lastGridRight()).toBe(axisLayout(null, [1, 2, 3, 4]).gridRight);
  });

  it('does not rebuild the option for a resize within one step', () => {
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />);
    reportWidth(1187);
    const afterFirst = mocks.options.length;
    reportWidth(1163);

    expect(mocks.options.length).toBe(afterFirst);
  });

  it('never measures a single-axis run, so a resize cannot reset its zoom', () => {
    render(<RunTimeSeriesChart data={singleUnitRun} layout={SINGLE_UNIT_LAYOUT} />);

    expect(callbacks).toHaveLength(0);
    expect(lastGridRight()).toBe(axisLayout(null, [1]).gridRight);
  });

  it('never measures a run left with one drawn axis by its layout', () => {
    render(
      <RunTimeSeriesChart
        data={fourUnitRun}
        layout={{ ...FOUR_UNIT_LAYOUT, hidden: ['pH', 'OD600', 'TEMP'] }}
      />
    );

    expect(callbacks).toHaveLength(0);
  });

  it('takes its height from the shared class and lets the chart fill it', () => {
    vi.stubGlobal('innerWidth', 390);
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />);

    expect(screen.getByTestId('chart').parentElement).toHaveClass(
      ...RUN_CHART_HEIGHT_CLASS.split(' ')
    );
    expect(lastHeight()).toBe('100%');
  });

  it('renders a phone mount once, so it builds one option', () => {
    vi.stubGlobal('innerWidth', 390);
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />);

    expect(mocks.options).toHaveLength(1);
  });

  it('replaces the option rather than merging it, without deferring the render', () => {
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />);

    expect(mocks.renderProps.at(-1)).toEqual({ notMerge: true, lazyUpdate: undefined });
  });

  it('disconnects the observer on unmount', () => {
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />).unmount();

    expect(disconnects).toBe(1);
  });
});
