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

import { MetricHoverCard } from '../metric-hover-card';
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
      // A real colour per slot: an invalid value is dropped from the style attribute,
      // and a swatch that is never painted cannot be asserted on.
      slotColor={(slot) => `rgb(${slot}, 0, 0)`}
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

  // The verifier's browser produced "Cannot read properties of undefined (reading
  // 'clearRect')", which reads as data loss to a scientist and is not something they can
  // act on. The exception's own words stay reachable -- title attribute, and the console,
  // which `ErrorBoundary` writes to for every error it catches.
  it('states what the reader can do, and keeps the exception on the title', async () => {
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer')]);

    const cause = await screen.findByText(
      'The chart could not be drawn. Retry, or reload the page.'
    );
    expect(cause).toHaveAttribute('title', 'Chart engine failed');
    expect(screen.queryByText('Chart engine failed')).not.toBeInTheDocument();
  });

  it('counts the failures in one banner above the grid', async () => {
    state.throwFor = new Set(['Titer', 'Lactate']);
    renderGrid([panel('Glucose'), panel('Titer'), panel('Lactate')]);

    expect(await screen.findByTestId('panel-failure-banner')).toHaveTextContent(
      '2 of 3 panels failed to draw.'
    );
  });

  // The design's failed panel keeps a loaded panel's header row and changes only the
  // body. Without the swatch and the unit, the reader has to find the missing reading by
  // elimination against the chip bar.
  it('keeps the swatch and the unit a loaded panel would have shown', async () => {
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer')]);

    const failed = await screen.findByTestId('metric-panel-failed');
    expect(failed).toHaveTextContent('g/L');
    // Slot 1: the failure must not renumber the colours the surviving panels wear.
    expect(failed.querySelector('[style*="rgb(1, 0, 0)"]')).not.toBeNull();
  });

  it('has no banner when every panel drew', () => {
    renderGrid([panel('Glucose'), panel('Titer')]);

    expect(screen.queryByTestId('panel-failure-banner')).not.toBeInTheDocument();
  });

  // A single grid-wide token put every panel's key up, so retrying one broken panel
  // remounted all twelve -- new ECharts instances, and the reader's zoom and cursor gone.
  it('leaves the healthy panels mounted while the failed ones are retried', async () => {
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer')]);
    const user = userEvent.setup();

    await screen.findByTestId('metric-panel-failed');
    const survivor = screen.getByTestId('metric-panel');
    state.throwFor = new Set();
    await user.click(screen.getByRole('button', { name: /Retry failed panel/ }));

    await screen.findAllByTestId('metric-panel');
    const drawn = screen.getAllByTestId('metric-panel');
    expect(drawn).toHaveLength(2);
    // The *same DOM node*, which is what "its chart instance was not thrown away" looks
    // like from outside: a remount would have replaced it with a new one.
    expect(drawn).toContain(survivor);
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

describe('MetricHoverCard', () => {
  function renderCard(
    rows: React.ComponentProps<typeof MetricHoverCard>['rows'],
    props: Partial<React.ComponentProps<typeof MetricHoverCard>> = {}
  ) {
    return render(
      <MetricHoverCard
        hours={6}
        runStartMs={null}
        rows={rows}
        slotColor={(slot) => `rgb(${slot}, 0, 0)`}
        position={{ left: 0, top: 0 }}
        {...props}
      />
    );
  }

  // The footer used to take the first flagged row's word for the whole list, so a suspect
  // reading beside a bad one was reported as two suspects.
  it('gives each flagged reading its own quality, not the first one’s', () => {
    renderCard([
      { code: 'ph', name: 'Acidity', unit: null, value: 7, slot: 0, quality: 'suspect' },
      { code: 'titer', name: 'Titer', unit: 'g/L', value: 2, slot: 1, quality: 'bad' },
    ]);

    const footer = screen.getByTestId('metric-hover-card').lastElementChild;
    expect(footer).toHaveTextContent('Suspect: Acidity');
    expect(footer).toHaveTextContent('Bad: Titer');
    expect(footer).toHaveTextContent('flagged by a quality rule');
  });

  it('says nothing about quality when nothing is flagged', () => {
    renderCard([{ code: 'ph', name: 'Acidity', unit: null, value: 7, slot: 0 }]);

    expect(screen.queryByText(/flagged by a quality rule/)).not.toBeInTheDocument();
  });

  // Run detail's rows are metrics, so each one keeps the unit that belongs to its number.
  it('prints the unit beside every value by default', () => {
    renderCard([{ code: 'titer', name: 'Titer', unit: 'g/L', value: 1.427, slot: 0 }]);

    expect(screen.getByTestId('metric-hover-card')).toHaveTextContent('g/L');
  });

  // Compare's rows are runs of one metric, and the subtitle already names its unit —
  // six rows reading "1.427 g/L" would print one fact six more times.
  it('drops the row units when the card carries the unit in its subtitle', () => {
    renderCard(
      [
        { code: 'a', name: 'run_a', unit: 'g/L', value: 1.427, slot: 0 },
        { code: 'b', name: 'run_b', unit: 'g/L', value: 2.1, slot: 1 },
      ],
      { showRowUnits: false, subtitle: 'Product Concentration g/L' }
    );

    expect(screen.getByTestId('hover-card-subtitle')).toHaveTextContent('g/L');
    for (const row of ['1.427', '2.1']) {
      expect(screen.getByText(row).textContent).toBe(row);
    }
  });
});

describe('MetricTableSheet', () => {
  it('puts the unit in the header and never in a cell', () => {
    // A column of "7.05 pH" three hundred times is three hundred copies of one fact.
    render(<MetricTableSheet panel={panel('Titer')} runStartMs={null} onOpenChange={vi.fn()} />);

    expect(screen.getByRole('columnheader', { name: 'Titer g/L' })).toBeInTheDocument();
    for (const cell of screen.getAllByRole('cell')) {
      expect(cell.textContent).not.toContain('g/L');
    }
  });

  // Same tailwind-merge trap as the Compare sheets: a bare `sm:max-w-lg` did not replace
  // the variant-prefixed base, so this sheet rendered at 384 rather than 512.
  it('keeps its own width against the sheet default', () => {
    render(<MetricTableSheet panel={panel('Titer')} runStartMs={null} onOpenChange={vi.fn()} />);

    const sheet = screen.getByTestId('metric-table-sheet');
    expect(sheet).toHaveClass('data-[side=right]:sm:max-w-lg');
    expect(sheet).not.toHaveClass('data-[side=right]:sm:max-w-sm');
  });

  it('omits the clock column for a run with no absolute start', () => {
    render(<MetricTableSheet panel={panel('Titer')} runStartMs={null} onOpenChange={vi.fn()} />);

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
