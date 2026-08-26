import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const state = vi.hoisted(() => ({ throwFor: new Set<string>() }));

// The real panel mounts ECharts on a canvas happy-dom cannot paint. This stub also gives
// the suite the one thing it is here to test: a panel that throws while the others do not.
vi.mock('@/components/charts/metric-panel', () => ({
  MetricPanel: ({ chart }: { chart: { metricName: string } }) => {
    if (state.throwFor.has(chart.metricName)) throw new Error('Chart engine failed');
    return <div data-testid="metric-panel" data-metric={chart.metricName} />;
  },
}));

import { MetricPanelGrid, type MetricPanelSpec } from '../metric-panel-grid';
import { MetricTableSheet } from '../metric-table-sheet';

function panel(name: string, overrides: Partial<MetricPanelSpec> = {}): MetricPanelSpec {
  return {
    code: name.toLowerCase(),
    name,
    unit: 'g/L',
    points: [
      [0, 1],
      [6, 2],
    ],
    assayPoints: [],
    footnote: 'showing 2 points',
    ...overrides,
  };
}

function renderGrid(panels: MetricPanelSpec[]) {
  return render(
    <MetricPanelGrid
      panels={panels}
      groupId="test-group"
      xDomain={[0, 12]}
      xMode="relative"
      runStartMs={null}
      events={[]}
      productionBand={null}
      slotColor={(slot) => `slot-${slot}`}
      onExportPanel={vi.fn()}
    />
  );
}

beforeEach(() => {
  state.throwFor = new Set();
  // The boundary logs what it caught; the suite is asserting the recovery, not the noise.
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => vi.restoreAllMocks());

describe('MetricPanelGrid partial failure', () => {
  it('keeps one panel’s failure inside that panel', async () => {
    // The grid's whole value is that the other readings survive; a boundary around the
    // grid would answer a broken pH panel by blanking the run.
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer'), panel('Lactate')]);

    expect(await screen.findByTestId('metric-panel-failed')).toHaveTextContent(
      'Titer did not load'
    );
    expect(screen.getAllByTestId('metric-panel')).toHaveLength(2);
  });

  it('states the cause rather than a generic apology', async () => {
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer')]);

    expect(await screen.findByText('Chart engine failed')).toBeInTheDocument();
  });

  it('counts the failures in one banner above the grid', async () => {
    state.throwFor = new Set(['Titer', 'Lactate']);
    renderGrid([panel('Glucose'), panel('Titer'), panel('Lactate')]);

    expect(await screen.findByTestId('panel-failure-banner')).toHaveTextContent(
      '2 of 3 panels failed to draw.'
    );
  });

  it('has no banner when every panel drew', () => {
    renderGrid([panel('Glucose'), panel('Titer')]);

    expect(screen.queryByTestId('panel-failure-banner')).not.toBeInTheDocument();
  });

  it('redraws the failed panels on retry', async () => {
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer')]);
    const user = userEvent.setup();

    await screen.findByTestId('metric-panel-failed');
    state.throwFor = new Set();
    await user.click(screen.getByRole('button', { name: /Retry failed panel/ }));

    expect(await screen.findAllByTestId('metric-panel')).toHaveLength(2);
    expect(screen.queryByTestId('panel-failure-banner')).not.toBeInTheDocument();
  });
});

describe('MetricTableSheet', () => {
  it('puts the unit in the header and never in a cell', () => {
    // A column of "7.05 pH" three hundred times is three hundred copies of one fact.
    render(
      <MetricTableSheet panel={panel('Titer')} runStartMs={null} onOpenChange={vi.fn()} />
    );

    expect(screen.getByRole('columnheader', { name: 'Titer g/L' })).toBeInTheDocument();
    for (const cell of screen.getAllByRole('cell')) {
      expect(cell.textContent).not.toContain('g/L');
    }
  });

  it('omits the clock column for a run with no absolute start', () => {
    render(
      <MetricTableSheet panel={panel('Titer')} runStartMs={null} onOpenChange={vi.fn()} />
    );

    expect(screen.queryByRole('columnheader', { name: 'Clock time' })).not.toBeInTheDocument();
  });

  it('lists an offline metric’s results, with their quality as a glyph and a word', () => {
    render(
      <MetricTableSheet
        panel={panel('Optical Density (600nm)', {
          unit: null,
          points: [],
          assayPoints: [{ hours: 6, value: 4.2, quality: 'suspect' }],
        })}
        runStartMs={null}
        onOpenChange={vi.fn()}
      />
    );

    expect(screen.getByRole('cell', { name: /Suspect/ })).toBeInTheDocument();
  });

  it('renders nothing while no panel is chosen', () => {
    render(<MetricTableSheet panel={null} runStartMs={null} onOpenChange={vi.fn()} />);

    expect(screen.queryByTestId('metric-table-sheet')).not.toBeInTheDocument();
  });
});
