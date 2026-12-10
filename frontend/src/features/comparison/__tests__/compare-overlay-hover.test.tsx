import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { CohortPanel } from '../lib/compare-cohort';
import { cohortSample, runAPanel } from './cohort-panel-fixtures';

const chart = {
  dispatched: [] as unknown[],
  handlers: {} as Record<string, () => void>,
};

// happy-dom cannot paint a canvas. The chart maps 10 px to an hour from the 44 px y gutter
// of a 172 px wide overlay, and records the actions it is sent.
vi.mock('echarts-for-react/lib/core', async () => {
  const { useLayoutEffect } = await import('react');
  return {
    default: function Chart({
      onChartReady,
      onEvents,
    }: {
      onChartReady: (instance: unknown) => void;
      onEvents: Record<string, () => void>;
    }) {
      chart.handlers = onEvents;
      useLayoutEffect(() => {
        onChartReady({
          isDisposed: () => false,
          resize: () => undefined,
          setOption: () => undefined,
          dispatchAction: (action: unknown) => chart.dispatched.push(action),
          containPixel: (_finder: unknown, [x, y]: number[]) =>
            x >= 44 && x <= 164 && y >= 20 && y <= 270,
          convertFromPixel: (_finder: unknown, x: number) => (x - 44) / 10,
          convertToPixel: (_finder: unknown, hours: number) => hours * 10 + 44,
        });
      }, [onChartReady]);
      return <div />;
    },
  };
});

import { CompareOverlay } from '../components/compare-overlay';

let plotBox: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  chart.dispatched = [];
  plotBox = vi
    .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
    .mockReturnValue(DOMRect.fromRect({ x: 0, y: 0, width: 172, height: 322 }));
});

afterEach(() => {
  plotBox.mockRestore();
});

function titerPanel(): CohortPanel {
  return runAPanel(
    { code: 'titer', name: 'Titer', unit: 'g/L' },
    [
      cohortSample({ hours: 2, timeHours: 2, value: 1 }),
      cohortSample({ hours: 8, timeHours: 8, value: 4 }),
    ],
    [0, 5]
  );
}

function lastCursorHours(): number | null {
  const action = chart.dispatched.at(-1) as {
    currTrigger?: string;
    axesInfo?: { value: number }[];
  };
  return action.currTrigger === 'leave' ? null : (action.axesInfo?.[0]?.value ?? null);
}

function renderOverlay() {
  render(
    <CompareOverlay
      panels={[titerPanel()]}
      cohortRunCount={1}
      xDomain={[0, 12]}
      xMode="relative"
      clockOriginMs={null}
      eventBands={[{ label: 'Foam out', from: 4, to: 4, kind: 'foam_out' }]}
      slotColor={() => 'rgb(0, 0, 0)'}
      highlightRunId={null}
    />
  );
  return screen.getByTestId('compare-overlay');
}

it('puts the crosshair and the card at the event under the pointer, between samples', () => {
  const overlay = renderOverlay();

  // 86 px is 4.2 h: 2 px from the foam-out mark, and nearer the 2 h sample than the 8 h one.
  fireEvent.mouseMove(overlay, { clientX: 86, clientY: 100 });

  const card = screen.getByTestId('metric-hover-card');
  expect(lastCursorHours()).toBe(4);
  expect(card).toHaveTextContent('4.0 h');
  expect(within(card).getByTestId('hover-card-events')).toHaveTextContent(/^Foam out$/);

  fireEvent.mouseMove(overlay, { clientX: 66, clientY: 100 });

  expect(lastCursorHours()).toBe(2);
  expect(screen.getByTestId('metric-hover-card')).toHaveTextContent('2.0 h');
  expect(screen.queryByTestId('hover-card-events')).not.toBeInTheDocument();
});

it('clears the card when a zoom moves the time under the pointer', () => {
  const overlay = renderOverlay();
  fireEvent.mouseMove(overlay, { clientX: 86, clientY: 100 });

  act(() => chart.handlers.datazoom());

  expect(screen.queryByTestId('metric-hover-card')).not.toBeInTheDocument();
  expect(lastCursorHours()).toBeNull();
});
