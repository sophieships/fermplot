import { render, waitFor } from '@testing-library/react';
import * as echarts from 'echarts/core';
import { StrictMode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MetricPanel } from '../metric-panel';
import { RunTimeSeriesChart } from '../run-time-series-chart';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { twoRunTiterChart } from './fixtures/metric-panel-chart';
import { singleUnitRun } from './fixtures/synthetic-runs';

vi.mock('next-themes', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }));

const noop = () => undefined;
const canvasContext = new Proxy(
  {},
  {
    get: (_target, key) => (key === 'measureText' ? () => ({ width: 0 }) : noop),
    set: () => true,
  }
);

let messages: string[] = [];

beforeEach(() => {
  messages = [];
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
    canvasContext as unknown as CanvasRenderingContext2D
  );
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(640);
  for (const method of ['warn', 'error'] as const) {
    vi.spyOn(console, method).mockImplementation((...args: unknown[]) => {
      messages.push(args.map(String).join(' '));
    });
  }
});

afterEach(() => {
  vi.restoreAllMocks();
});

function keptChart(container: HTMLElement) {
  const element = container.querySelector('.echarts-for-react');
  return element ? echarts.getInstanceByDom(element as HTMLElement) : undefined;
}

it('never calls into a disposed chart when a panel measures itself on mount', async () => {
  const { container, unmount } = render(
    <StrictMode>
      <MetricPanel chart={twoRunTiterChart()} groupId="panels" footnote={null} cursorHours={null} />
    </StrictMode>
  );
  await waitFor(() => expect(keptChart(container)?.getOption()).toBeTruthy());
  unmount();

  expect(messages.filter((line) => line.includes('disposed'))).toEqual([]);
});

it('draws the option a run chart was re-rendered with before its first frame', async () => {
  const layout = defaultAxisAssignment(singleUnitRun.variables);
  const { container, rerender } = render(
    <RunTimeSeriesChart data={singleUnitRun} layout={layout} />
  );
  rerender(<RunTimeSeriesChart data={singleUnitRun} layout={layout} showLegend={false} />);
  await waitFor(() => expect(keptChart(container)?.getOption()).toBeTruthy());

  expect(keptChart(container)?.getOption().legend).toEqual([]);
  expect(messages.filter((line) => line.includes('disposed'))).toEqual([]);
});
