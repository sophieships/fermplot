import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { MetricPanelAssayPoint } from '@/components/charts/metric-panel-option';
import { fixtureDescriptor, fixtureOrigin } from '@/lib/validation/__tests__/series-fixtures';

const instances = vi.hoisted(() => ({ dispatched: [] as unknown[][] }));

// The real panels, with ECharts replaced: happy-dom cannot paint a canvas. Each instance
// maps 10 px to an hour across a 120 px grid from the 54 px y gutter of a 182 px plot, and
// records the actions it is sent.
vi.mock('echarts-for-react/lib/core', async () => {
  const { useLayoutEffect, useState } = await import('react');
  return {
    default: function Chart({ onChartReady }: { onChartReady: (chart: unknown) => void }) {
      const [dispatched] = useState(() => {
        const actions: unknown[] = [];
        instances.dispatched.push(actions);
        return actions;
      });
      useLayoutEffect(() => {
        onChartReady({
          isDisposed: () => false,
          getOption: () => ({ dataZoom: [{ start: 0, end: 100 }] }),
          setOption: () => undefined,
          dispatchAction: (action: unknown) => dispatched.push(action),
          containPixel: (_finder: unknown, [x]: number[]) => x >= 54 && x <= 174,
          convertFromPixel: (_finder: unknown, x: number) => (x - 54) / 10,
          convertToPixel: (_finder: unknown, hours: number) => hours * 10 + 54,
        });
      }, [onChartReady, dispatched]);
      return <div />;
    },
  };
});

import { MetricPanelGrid, type MetricPanelSpec } from '../metric-panel-grid';

function panel(name: string, overrides: Partial<MetricPanelSpec>): MetricPanelSpec {
  const points = overrides.points ?? [];
  return {
    descriptor: fixtureDescriptor(),
    descriptors: [fixtureDescriptor()],
    observationOrigins: points.map((_, index) => fixtureOrigin(index)),
    code: name.toLowerCase(),
    metricCode: name.toLowerCase(),
    name,
    unit: 'g/L',
    points,
    qualities: points.map(() => 'good' as const),
    chartPoints: points,
    gapSpans: [],
    assayPoints: [],
    flaggedPoints: [],
    toleranceHours: 3,
    footnote: 'showing 2 points',
    ...overrides,
  };
}

let plotBox: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  instances.dispatched = [];
  plotBox = vi
    .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
    .mockReturnValue(DOMRect.fromRect({ x: 0, y: 0, width: 182, height: 200 }));
});

afterEach(() => {
  plotBox.mockRestore();
});

async function renderGridAndHoverGlucose(
  phPoints: MetricPanelAssayPoint[] = [
    { hours: 6, value: 6.8, quality: 'good', observation: 'S-06' },
  ]
) {
  render(
    <MetricPanelGrid
      panels={[
        panel('Glucose', {
          points: [
            [0, 1],
            [6, 2],
          ],
        }),
        panel('pH', {
          unit: null,
          assayPoints: phPoints,
        }),
      ]}
      groupId="test-group"
      xDomain={[0, 12]}
      xMode="relative"
      clockOriginMs={null}
      events={[]}
      productionBand={null}
      slotColor={(slot) => `rgb(${slot}, 0, 0)`}
      seriesSlots={
        new Map([
          ['glucose', 3],
          ['ph', 5],
        ])
      }
      onExportPanel={vi.fn()}
    />
  );
  const plot = await screen.findByRole('img', { name: 'Glucose against elapsed hours' });

  fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 114, clientY: 40 });
  fireEvent.pointerMove(plot, { clientX: 114, clientY: 40 });
  return plot;
}

function lastCursorHours(panel: number): number | null {
  const action = instances.dispatched[panel].at(-1) as {
    currTrigger?: string;
    axesInfo?: { value: number }[];
  };
  return action.currTrigger === 'leave' ? null : (action.axesInfo?.[0]?.value ?? null);
}

describe('MetricPanelGrid hover beside an assay-only panel (#587)', () => {
  it('keeps the card at the hovered curve’s hours', async () => {
    await renderGridAndHoverGlucose();

    const card = screen.getByTestId('metric-hover-card');
    expect(card).toHaveTextContent('6.0 h');
    expect(within(card).getByTestId('hover-row-value-glucose')).toHaveTextContent('2 g/L');
    expect(within(card).getByTestId('hover-row-value-ph')).toHaveTextContent('6.8');
  });

  it('draws the hovered panel’s time on every panel and names each row’s nearest observation (#1267)', async () => {
    render(
      <MetricPanelGrid
        panels={[
          panel('Glucose', {
            points: [
              [0, 1],
              [5, 2],
            ],
          }),
          panel('pH', {
            unit: null,
            assayPoints: [{ hours: 6, value: 6.8, quality: 'good' }],
          }),
        ]}
        groupId="test-group"
        xDomain={[0, 12]}
        xMode="relative"
        clockOriginMs={null}
        events={[]}
        productionBand={null}
        slotColor={(slot) => `rgb(${slot}, 0, 0)`}
        seriesSlots={new Map()}
        onExportPanel={vi.fn()}
      />
    );
    const plot = await screen.findByRole('img', { name: 'pH against elapsed hours' });

    fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 134, clientY: 40 });
    fireEvent.pointerMove(plot, { clientX: 134, clientY: 40 });

    const card = screen.getByTestId('metric-hover-card');
    expect(card).toHaveTextContent('6.0 h');
    expect([lastCursorHours(0), lastCursorHours(1)]).toEqual([6, 6]);
    expect(within(card).getByTestId('hover-row-value-glucose')).toHaveTextContent(/^2 g\/L$/);
    expect(within(card).getByTestId('hover-row-detail-glucose')).toHaveTextContent(/^@ 5\.0 h$/);
    expect(within(card).getByTestId('hover-row-value-ph')).toHaveTextContent(/^6\.8$/);
    expect(within(card).queryByTestId('hover-row-detail-ph')).not.toBeInTheDocument();
  });

  it('names the sample of the matched assay point and colours rows by series slot (#1265, #1266)', async () => {
    await renderGridAndHoverGlucose();

    const card = screen.getByTestId('metric-hover-card');
    expect(within(card).getByTestId('hover-row-detail-ph')).toHaveTextContent(/^S-06$/);
    const swatches = screen.getByTestId('hover-card-rows').querySelectorAll('line');
    expect([...swatches].map((swatch) => swatch.getAttribute('stroke'))).toEqual([
      'rgb(3, 0, 0)',
      'rgb(5, 0, 0)',
    ]);
  });

  it('counts the observations at the hovered time that the row does not show', async () => {
    await renderGridAndHoverGlucose([
      { hours: 6, value: 6.8, quality: 'good', observation: 'S-06 · HPLC' },
      { hours: 6, value: 7.1, quality: 'good', observation: 'S-07 · YSI' },
    ]);

    const card = screen.getByTestId('metric-hover-card');
    expect(within(card).getByTestId('hover-row-detail-ph')).toHaveTextContent(
      /^S-06 · HPLC \+1 more at this time$/
    );
  });

  it('hides the card when the pointer leaves the hovered panel', async () => {
    const plot = await renderGridAndHoverGlucose();

    fireEvent.pointerLeave(plot);

    expect(screen.queryByTestId('metric-hover-card')).not.toBeInTheDocument();
    expect([lastCursorHours(0), lastCursorHours(1)]).toEqual([null, null]);
  });
});
