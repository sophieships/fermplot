import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { RunDataResponse } from '@/lib/validation/runs.schema';

const mocks = vi.hoisted(() => ({
  options: [] as Array<{ grid: { right: number | string } }>,
  styles: [] as Array<Record<string, unknown>>,
  renderProps: [] as Array<{ notMerge?: boolean; lazyUpdate?: boolean }>,
}));

vi.mock('next-themes', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }));

// Standing in for the chart keeps this off happy-dom's unpaintable canvas and
// exposes the option the component actually hands ECharts.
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

// The shared setup mocks ResizeObserver as a no-op, so nothing here can observe
// a measurement without a stub that hands the callback back.
const callbacks: ResizeObserverCallback[] = [];
const observed: Element[] = [];
let disconnects = 0;

class StubResizeObserver implements ResizeObserver {
  constructor(callback: ResizeObserverCallback) {
    callbacks.push(callback);
  }
  // Recorded, not ignored: a stub that drops the target lets `observe` be
  // deleted from the component with every test still green.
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

    // Floored to the 50px step, so the layout budgets for no more width than
    // the canvas has.
    expect(lastGridRight()).toBe(axisLayout(1150, [1, 2, 3, 4]).gridRight);
  });

  it('ignores a collapsed container rather than reading it as no room', () => {
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />);
    const before = mocks.options.length;
    reportWidth(0);

    expect(mocks.options.length).toBe(before);
    expect(lastGridRight()).toBe(axisLayout(null, [1, 2, 3, 4]).gridRight);
  });

  // A resize that does not cross a step must not rebuild, because every rebuild
  // is a notMerge setOption and costs the user their zoom.
  it('does not rebuild the option for a resize within one step', () => {
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />);
    reportWidth(1187);
    const afterFirst = mocks.options.length;
    reportWidth(1163);

    expect(mocks.options.length).toBe(afterFirst);
  });

  // Not because the option ignores the width -- below a 240px container the
  // reserve scales -- but because never measuring is what keeps the zoom.
  it('never measures a single-axis run, so a resize cannot reset its zoom', () => {
    render(<RunTimeSeriesChart data={singleUnitRun} layout={SINGLE_UNIT_LAYOUT} />);

    expect(callbacks).toHaveLength(0);
    expect(lastGridRight()).toBe(axisLayout(null, [1]).gridRight);
  });

  // The stored layout is what decides the axis count now, and it can hide its
  // way down to one axis; measuring then would cost the zoom for nothing.
  it('never measures a run left with one drawn axis by its layout', () => {
    render(
      <RunTimeSeriesChart
        data={fourUnitRun}
        layout={{ ...FOUR_UNIT_LAYOUT, hidden: ['pH', 'OD600', 'TEMP'] }}
      />
    );

    expect(callbacks).toHaveLength(0);
  });

  // #478: 450px is over half of a 390x844 phone. A class pair means the first
  // painted frame is already the right size, where the `useIsMobile` swap it
  // replaced reported only after that frame -- painting 450 and then dropping to
  // 300. The height itself now reaches ECharts as a resize(); a rotation still
  // rebuilds a multi-axis option, because it changes the measured width too.
  // Where the height comes from, not how tall it renders -- happy-dom lays nothing
  // out, so the pixels are `run-time-series-option.test.tsx`'s geometry block. The
  // class goes on a wrapper because `echarts-for-react` spreads its own
  // `{ height: 300 }` into the inline style and an inline height beats a class.
  it('takes its height from the shared class and lets the chart fill it', () => {
    vi.stubGlobal('innerWidth', 390);
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />);

    expect(screen.getByTestId('chart').parentElement).toHaveClass(
      ...RUN_CHART_HEIGHT_CLASS.split(' ')
    );
    expect(lastHeight()).toBe('100%');
  });

  // A render count, deliberately: the `useIsMobile` swap this replaced reported
  // after the first paint, so a phone mount rendered twice and built a second
  // option, and the zoom survived only on `echarts-for-react` deep-comparing the
  // two. A legitimate second render would fail this -- and should be looked at,
  // because on a phone that is what the flash looked like.
  it('renders a phone mount once, so it builds one option', () => {
    vi.stubGlobal('innerWidth', 390);
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />);

    expect(mocks.options).toHaveLength(1);
  });

  // Merging instead of replacing leaves the axes of a layout the user has just
  // changed behind, and `lazyUpdate` parks the render pass until a frame that may
  // never come (#449). The repo-wide source scan in `echarts-render-props.test.ts`
  // catches a new `lazyUpdate` call site; this catches this chart losing its
  // `notMerge`.
  it('replaces the option rather than merging it, without deferring the render', () => {
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />);

    // The last render's props, not the whole list: the render count is the test
    // above's business, and this one should fail only for its own reason.
    expect(mocks.renderProps.at(-1)).toEqual({ notMerge: true, lazyUpdate: undefined });
  });

  it('disconnects the observer on unmount', () => {
    render(<RunTimeSeriesChart data={fourUnitRun} layout={FOUR_UNIT_LAYOUT} />).unmount();

    expect(disconnects).toBe(1);
  });
});
