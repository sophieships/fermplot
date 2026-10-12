import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fixtureDescriptor, fixtureOrigin } from '@/lib/validation/__tests__/series-fixtures';

type ChartEvents = Record<string, (event?: unknown) => void>;

const instances = vi.hoisted(() => ({ events: [] as ChartEvents[] }));

// The real panels, with ECharts replaced: happy-dom cannot paint a canvas, so each
// instance's events are played by hand in the order the connected group emits them.
vi.mock('echarts-for-react/lib/core', () => ({
  default: ({ onEvents }: { onEvents: ChartEvents }) => {
    if (!instances.events.includes(onEvents)) instances.events.push(onEvents);
    return <div />;
  },
}));

import { MetricPanelGrid, type MetricPanelSpec } from '../metric-panel-grid';

function panel(name: string, overrides: Partial<MetricPanelSpec>): MetricPanelSpec {
  const points = overrides.points ?? [];
  return {
    descriptor: fixtureDescriptor(),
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

beforeEach(() => {
  instances.events = [];
});

function renderGridAndHoverGlucose() {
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
      onExportPanel={vi.fn()}
    />
  );
  const [curve, assayOnly] = instances.events;
  const plot = screen.getByRole('img', { name: 'Glucose against elapsed hours' });

  fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 100, clientY: 100 });
  fireEvent.pointerEnter(plot);
  act(() => {
    curve.updateAxisPointer({ axesInfo: [{ axisDim: 'x', value: 6 }] });
    assayOnly.updateAxisPointer({ axesInfo: [] });
  });
  return plot;
}

describe('MetricPanelGrid hover beside an assay-only panel (#587)', () => {
  it('keeps the card at the hovered curve’s hours', () => {
    renderGridAndHoverGlucose();

    const card = screen.getByTestId('metric-hover-card');
    expect(card).toHaveTextContent('6.0 h');
    expect(within(card).getByTestId('hover-row-value-glucose')).toHaveTextContent('2 g/L');
    expect(within(card).getByTestId('hover-row-value-ph')).toHaveTextContent('6.8');
  });

  it('hides the card when the pointer leaves the hovered panel', () => {
    const plot = renderGridAndHoverGlucose();

    fireEvent.pointerLeave(plot);

    expect(screen.queryByTestId('metric-hover-card')).not.toBeInTheDocument();
  });
});
