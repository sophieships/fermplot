import { act, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The live instance: its zoom as ECharts reports it, and the actions the panel dispatches.
const instance = vi.hoisted(() => ({
  zoom: { start: 0, end: 100 },
  dispatched: [] as unknown[],
  events: {} as Record<string, (event: unknown) => void>,
}));

// Mocked: happy-dom cannot paint a canvas, and these tests read the panel chrome and the
// actions the panel dispatches.
vi.mock('echarts-for-react/lib/core', async () => {
  const { useLayoutEffect } = await import('react');
  return {
    default: function Chart({
      onEvents,
      onChartReady,
    }: {
      onEvents: Record<string, (event: unknown) => void>;
      onChartReady: (chart: unknown) => void;
    }) {
      instance.events = onEvents;
      useLayoutEffect(() => {
        onChartReady({
          isDisposed: () => false,
          getOption: () => ({ dataZoom: [instance.zoom] }),
          setOption: () => undefined,
          dispatchAction: (action: unknown) => instance.dispatched.push(action),
          // 10 px an hour across a 120 px grid from the 54 px y gutter (182 px plot, below).
          containPixel: (_finder: unknown, [x]: number[]) => x >= 54 && x <= 174,
          convertFromPixel: (_finder: unknown, x: number) => (x - 54) / 10,
          convertToPixel: (_finder: unknown, hours: number) => hours * 10 + 54,
        });
      }, [onChartReady]);
      return <div data-testid="metric-panel-chart" />;
    },
  };
});

import { MetricPanel, type MetricPanelProps } from '../metric-panel-chart';

function chart(overrides: Partial<MetricPanelProps['chart']> = {}): MetricPanelProps['chart'] {
  return {
    metricName: 'OD600',
    unit: 'AU',
    points: [
      [0, 0.4],
      [12, 1.8],
    ],
    gapSpans: [],
    assayPoints: [],
    flaggedPoints: [],
    events: [],
    productionBand: null,
    xDomain: [0, 12],
    xMode: 'relative',
    clockOriginMs: null,
    slot: 0,
    ...overrides,
  };
}

function renderPanel(props: Partial<MetricPanelProps> = {}) {
  return render(
    <MetricPanel
      chart={chart()}
      groupId="panels"
      footnote="showing 2 points"
      cursorHours={null}
      {...props}
    />
  );
}

function zoomActions() {
  return instance.dispatched.filter((action) => (action as { type: string }).type === 'dataZoom');
}

async function openMenu() {
  await userEvent.setup().click(screen.getByRole('button', { name: 'OD600 panel menu' }));
}

describe('MetricPanel y axis scale (#803)', () => {
  it('explains an unrepresentable value span to screen readers', () => {
    renderPanel({ chart: chart({ yDomain: [-1e308, 1e308] }) });
    expect(screen.getByRole('img')).toHaveAccessibleName(/Range too wide to draw/);
  });

  it('offers the scale only when the page can act on it', async () => {
    renderPanel();
    await openMenu();

    expect(screen.queryByRole('menuitemradio', { name: 'Log₁₀' })).not.toBeInTheDocument();
  });

  it('reports the reader’s choice from the panel menu', async () => {
    const onYScaleChange = vi.fn();
    renderPanel({ onYScaleChange });
    await openMenu();

    await userEvent.setup().click(screen.getByRole('menuitemradio', { name: 'Log₁₀' }));

    expect(onYScaleChange).toHaveBeenCalledWith('log');
  });

  it('offers Log disabled, with the reason, when the page says it cannot draw it (#895)', async () => {
    const onYScaleChange = vi.fn();
    renderPanel({
      onYScaleChange,
      logUnavailableReason: 'Log needs values above 0; 3 points are 0 or below.',
    });
    await openMenu();

    const log = screen.getByRole('menuitemradio', { name: 'Log₁₀' });
    expect(log).toHaveAttribute('aria-disabled', 'true');
    expect(log).toHaveAccessibleDescription('Log needs values above 0; 3 points are 0 or below.');
    await userEvent.setup().click(log);
    expect(onYScaleChange).not.toHaveBeenCalled();
  });

  it('lets the keyboard reach the disabled Log item, so its reason is read (#895)', async () => {
    renderPanel({
      onYScaleChange: vi.fn(),
      logUnavailableReason: 'Log needs values above 0; 3 points are 0 or below.',
    });
    await openMenu();

    await userEvent.setup().keyboard('{End}');

    expect(screen.getByRole('menuitemradio', { name: 'Log₁₀' })).toHaveFocus();
  });

  it('keeps the zoomed window when the scale changes (#895)', () => {
    instance.dispatched.length = 0;
    instance.zoom = { start: 25, end: 75 };
    const { rerender } = renderPanel();

    rerender(
      <MetricPanel
        chart={chart({ yScale: 'log' })}
        groupId="panels"
        footnote="showing 2 points"
        cursorHours={null}
      />
    );

    expect(zoomActions()).toEqual([{ type: 'dataZoom', start: 25, end: 75 }]);
  });

  it('starts unzoomed when the x domain changes (#895)', () => {
    instance.dispatched.length = 0;
    instance.zoom = { start: 25, end: 75 };
    const { rerender } = renderPanel();

    rerender(
      <MetricPanel
        chart={chart({ xDomain: [0, 24] })}
        groupId="panels"
        footnote="showing 2 points"
        cursorHours={null}
      />
    );

    expect(zoomActions()).toEqual([]);
  });

  it('tags the header while the axis is logarithmic', () => {
    const { rerender } = renderPanel();
    expect(screen.queryByTitle('Logarithmic y axis, base 10')).not.toBeInTheDocument();

    rerender(
      <MetricPanel
        chart={chart({ yScale: 'log' })}
        groupId="panels"
        footnote="showing 2 points"
        cursorHours={null}
      />
    );
    expect(screen.getByTitle('Logarithmic y axis, base 10')).toHaveTextContent('log');
  });

  it('says how many points the log axis left out', () => {
    renderPanel({
      chart: chart({
        yScale: 'log',
        points: [
          [0, 0.4],
          [6, 0],
          [12, -1],
        ],
      }),
    });

    expect(screen.getByText('2 nonpositive points not drawn on the log axis')).toBeInTheDocument();
  });

  it('explains an empty log view and names the way back', () => {
    renderPanel({
      chart: chart({
        yScale: 'log',
        points: [
          [0, 0],
          [12, -1],
        ],
      }),
    });

    expect(
      screen.getByText(
        'No positive values to draw on a log axis. Choose Linear from the panel menu.'
      )
    ).toBeInTheDocument();
    expect(screen.getByTestId('metric-panel-chart')).toBeInTheDocument();
  });
});

describe('MetricPanel shared cursor (#587, #1267)', () => {
  function plot() {
    return screen.getByRole('img', { name: 'OD600 against elapsed hours' });
  }

  let plotBox: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    plotBox = vi
      .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
      .mockReturnValue(DOMRect.fromRect({ x: 0, y: 0, width: 182, height: 200 }));
  });

  afterEach(() => {
    plotBox.mockRestore();
  });

  it('reports the plotted time nearest the pointer and clears it on leaving', () => {
    const onCursorChange = vi.fn();
    renderPanel({ onCursorChange });

    fireEvent.pointerMove(plot(), { clientX: 74, clientY: 40 });
    fireEvent.pointerMove(plot(), { clientX: 30, clientY: 40 });
    fireEvent.pointerMove(plot(), { clientX: 164, clientY: 40 });
    fireEvent.pointerLeave(plot());

    expect(onCursorChange.mock.calls).toEqual([[0], [null], [12], [null]]);
  });

  it('snaps only to readings inside the zoomed window', () => {
    const onCursorChange = vi.fn();
    renderPanel({
      onCursorChange,
      chart: chart({
        points: [
          [-10, 0.2],
          [7, 0.9],
        ],
      }),
    });

    fireEvent.pointerMove(plot(), { clientX: 56, clientY: 40 });

    expect(onCursorChange.mock.calls).toEqual([[7]]);
  });

  it('clears a reading only when scrolling moves the plot after inspection starts', () => {
    const onCursorChange = vi.fn();
    renderPanel({ cursorHours: 0, onInspect: vi.fn(), onCursorChange });

    fireEvent.scroll(document);
    expect(onCursorChange).not.toHaveBeenCalled();

    plotBox.mockReturnValue(DOMRect.fromRect({ x: 0, y: -64, width: 182, height: 200 }));
    fireEvent.scroll(document);
    expect(onCursorChange).toHaveBeenCalledExactlyOnceWith(null);
  });

  it('clears the cursor when the window zooms under it', () => {
    const onCursorChange = vi.fn();
    renderPanel({ onCursorChange });

    fireEvent.pointerMove(plot(), { clientX: 164, clientY: 40 });
    act(() => instance.events.datazoom({ start: 25, end: 75 }));

    expect(onCursorChange.mock.calls).toEqual([[12], [null]]);
  });

  it('draws the group’s cursor time, whichever panel the pointer is over', () => {
    instance.dispatched = [];
    const { rerender } = renderPanel({ cursorHours: 24 });

    expect(instance.dispatched.at(-1)).toMatchObject({
      type: 'updateAxisPointer',
      x: 294,
      axesInfo: [{ axisDim: 'x', axisIndex: 0, value: 24 }],
    });

    rerender(
      <MetricPanel
        chart={chart()}
        groupId="panels"
        footnote="showing 2 points"
        cursorHours={null}
      />
    );

    expect(instance.dispatched.at(-1)).toEqual({ type: 'updateAxisPointer', currTrigger: 'leave' });
  });
});
