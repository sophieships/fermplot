import { act, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { RunSummaryEntry, RunSummaryResponse } from '@/lib/validation/runs.schema';
import { RunsTable } from '../components/runs-table';
import { NARROW_CONTAINER_WIDTH } from '../lib/narrow-container';
import { buildSummaryColumns } from '../lib/summary-columns';
import { RunStatus, type RunView } from '../types';
import { dataRows, renderWithProviders } from './test-utils';

function run(index: number, overrides: Partial<RunView> = {}): RunView {
  return {
    id: `run-${index}`,
    name: `Run ${index}`,
    status: RunStatus.COMPLETED,
    createdAt: new Date('2026-01-01T00:00:00Z'),
    startTime: new Date('2026-01-01T00:00:00Z'),
    tags: [],
    ...overrides,
  };
}

function entry(index: number, overrides: Partial<RunSummaryEntry> = {}): RunSummaryEntry {
  return {
    run_id: `run-${index}`,
    quality: { good: 100, suspect: 2, bad: 0 },
    mappings_to_review: 0,
    sparkline: {
      times: [0, 1, 2, 3],
      values: [1, 4, 2, 9],
      original_point_count: 400,
    },
    metrics: [{ code: 'titer', aggregation: 'last', value: 14.82, unit: 'g/L' }],
    ...overrides,
  };
}

const RESPONSE: RunSummaryResponse = {
  sparkline_metric: { code: 'vcd', name: 'Viable cell density', unit: '10⁶ cells/mL' },
  columns: [{ code: 'titer', name: 'Titer', aggregation: 'last', unit: 'g/L' }],
  runs: [],
};

function renderTable(runs: RunView[], entries: RunSummaryEntry[], loading = false) {
  const byRun = new Map(entries.map((item) => [item.run_id, item]));
  const columns = buildSummaryColumns({
    summary: { ...RESPONSE, runs: entries },
    byRun,
    loading,
    metricColumns: [{ code: 'titer', aggregation: 'last' }],
  });
  return renderWithProviders(
    <RunsTable
      runs={runs}
      onSelectionChange={vi.fn()}
      groupBy="none"
      runColumns={columns.runColumns}
      metricColumns={columns.metricTableColumns}
    />
  );
}

/**
 * The metric column's cell in a row, found from where its header sits.
 *
 * A literal index has to be rewritten every time the spec moves a column — it moved from
 * 5 to 7 when the metric columns went after Duration — and the header already knows.
 */
function metricCell(row: HTMLElement, header = 'Titer'): HTMLElement {
  const headers = screen.getAllByRole('columnheader');
  const index = headers.findIndex((cell) => cell.textContent?.includes(header));
  return within(row).getAllByRole('cell')[index];
}

describe('summary columns', () => {
  // Units live in the header beside the aggregate, never in a cell: fifty rows each
  // repeating "g/L" is fifty copies of one fact.
  it('names the metric, its unit and its aggregation in the header', () => {
    renderTable([run(1)], [entry(1)]);

    const header = screen.getByRole('columnheader', { name: /Titer/ });
    expect(header).toHaveTextContent('Titer');
    expect(header).toHaveTextContent('g/L');
    expect(header).toHaveTextContent('last');
    expect(metricCell(dataRows()[0])).toHaveTextContent('14.82');
    expect(metricCell(dataRows()[0])).not.toHaveTextContent('g/L');
  });


  // The spec's column table, in order: Select · Run · Status · Quality · Trend · Started ·
  // Duration · the reader's metric columns · Row actions. All the summary columns used to
  // be spliced in at one point, which put the metric columns between Trend and Started.
  it('puts the reader’s metric columns after Duration', () => {
    renderTable([run(1)], [entry(1)]);

    const headers = screen
      .getAllByRole('columnheader')
      .map((header) => header.textContent?.trim() ?? '');
    expect(headers).toHaveLength(9);
    expect(headers[3]).toContain('Quality');
    expect(headers[4]).toContain('trend');
    expect(headers[5]).toContain('Started');
    expect(headers[6]).toContain('Duration');
    expect(headers[7]).toContain('Titer');
    expect(headers[8]).toContain('Row actions');
  });
  // The header names the metric the server actually resolved, so a corpus with no cell
  // counting does not get a column called "VCD trend" over some other metric's curve.
  it('names the resolved headline metric in the trend header', () => {
    renderTable([run(1)], [entry(1)]);

    expect(
      screen.getByRole('columnheader', { name: 'Viable cell density trend' })
    ).toBeInTheDocument();
  });

  it('shows the quality glyph and its count, never colour alone', () => {
    renderTable([run(1)], [entry(1)]);

    const cell = within(dataRows()[0]).getAllByRole('cell')[3];
    expect(cell).toHaveTextContent('2 suspect');
    expect(cell).toHaveTextContent('0 bad');
    expect(cell).toHaveTextContent('!');
  });

  it('reads Clean when a run has no suspect or bad measurements', () => {
    renderTable([run(1)], [entry(1, { quality: { good: 100, suspect: 0, bad: 0 } })]);

    expect(within(dataRows()[0]).getAllByRole('cell')[3]).toHaveTextContent('Clean');
  });

  // A run with nothing ingested says why rather than showing three zeroes it does not
  // have.
  it('says why a run has no measurements instead of counting to zero', () => {
    renderTable(
      [run(1)],
      [
        entry(1, {
          quality: { good: 0, suspect: 0, bad: 0 },
          mappings_to_review: 23,
          sparkline: null,
        }),
      ]
    );

    const cell = within(dataRows()[0]).getAllByRole('cell')[3];
    expect(cell).toHaveTextContent('23 mappings to review');
    expect(cell).not.toHaveTextContent('0 bad');
  });

  it('leaves an em dash with a reason where a run has no value', () => {
    renderTable(
      [run(1)],
      [entry(1, { metrics: [{ code: 'titer', aggregation: 'last', value: null }] })]
    );

    const cell = metricCell(dataRows()[0]);
    expect(cell).toHaveTextContent('—');
    expect(within(cell).getByTitle('No Titer recorded for this run.')).toBeInTheDocument();
  });

  it('lines up a column of figures at the precision the instruments recorded', () => {
    renderTable(
      [run(1), run(2)],
      [
        entry(1, { metrics: [{ code: 'titer', aggregation: 'last', value: 14.82 }] }),
        entry(2, { metrics: [{ code: 'titer', aggregation: 'last', value: 4.0 }] }),
      ]
    );

    expect(metricCell(dataRows()[0])).toHaveTextContent('14.82');
    expect(metricCell(dataRows()[1])).toHaveTextContent('4.00');
  });

  // A run still producing data has no final count, so the cell does not claim one.
  it('says "Clean so far" while a run is still running', () => {
    renderTable(
      [run(1, { status: RunStatus.RUNNING })],
      [entry(1, { quality: { good: 100, suspect: 0, bad: 0 } })]
    );

    expect(within(dataRows()[0]).getAllByRole('cell')[3]).toHaveTextContent('Clean so far');
  });

  // Fifty ECharts instances for a mark 40px wide with no axes and no interaction is the
  // thing this column exists to avoid.
  it('draws fifty sparklines as inline SVG and no canvases at all', () => {
    const runs = Array.from({ length: 50 }, (_, index) => run(index));
    const entries = runs.map((_, index) => entry(index));
    const { container } = renderTable(runs, entries);

    expect(dataRows()).toHaveLength(50);
    expect(container.querySelectorAll('tbody svg[role="img"]')).toHaveLength(50);
    expect(container.querySelectorAll('canvas')).toHaveLength(0);
  });

  it('says what the trend is a trend of, for a reader who cannot see it', () => {
    renderTable([run(1)], [entry(1)]);

    expect(
      screen.getByRole('img', {
        name: 'Viable cell density in 10⁶ cells/mL trend over 400 readings',
      })
    ).toBeInTheDocument();
  });
});

// Until the summary answers — an empty page, a first paint — the header has only the
// metric code, and no surface in this product prints a raw enum at the reader.
describe('a metric column the summary has not resolved yet', () => {
  it('humanises the code rather than printing it', () => {
    const columns = buildSummaryColumns({
      summary: { sparkline_metric: null, columns: [], runs: [] },
      byRun: new Map(),
      loading: false,
      metricColumns: [{ code: 'glucose_delivered', aggregation: 'mean' }],
    });
    renderWithProviders(
      <RunsTable runs={[run(1)]} onSelectionChange={vi.fn()} groupBy="none" runColumns={columns.runColumns}
      metricColumns={columns.metricTableColumns} />
    );

    expect(screen.getByRole('columnheader', { name: /Glucose delivered/ })).toBeInTheDocument();
    expect(screen.queryByText('glucose_delivered')).not.toBeInTheDocument();
  });
});

// The rows for a new page commit before that page's summary request starts. Reading the
// gap as "the summary could not be read" put a false reason in every cell for a frame.
describe('a page whose summary has not been asked for yet', () => {
  it('reads as loading, not as a failure', () => {
    const columns = buildSummaryColumns({
      summary: undefined,
      byRun: new Map(),
      loading: true,
      metricColumns: [{ code: 'titer', aggregation: 'last' }],
    });
    const { container } = renderWithProviders(
      <RunsTable runs={[run(1)]} onSelectionChange={vi.fn()} groupBy="none" runColumns={columns.runColumns}
      metricColumns={columns.metricTableColumns} />
    );

    expect(container.querySelectorAll('[title="The run summary could not be read."]')).toHaveLength(
      0
    );
    expect(within(dataRows()[0]).getAllByRole('cell')[3]).not.toHaveTextContent('—');
  });

  it('says so plainly once the summary has answered and the run is not in it', () => {
    const columns = buildSummaryColumns({
      summary: { sparkline_metric: null, columns: [], runs: [] },
      byRun: new Map(),
      loading: false,
      metricColumns: [{ code: 'titer', aggregation: 'last' }],
    });
    renderWithProviders(
      <RunsTable runs={[run(1)]} onSelectionChange={vi.fn()} groupBy="none" runColumns={columns.runColumns}
      metricColumns={columns.metricTableColumns} />
    );

    // Both the quality cell and the metric cell say it: neither has anything to report,
    // and both name the same cause rather than one of them showing a bare dash.
    expect(
      within(dataRows()[0]).getAllByTitle('The run summary could not be read.')
    ).toHaveLength(2);
  });
});

// Outside the decimal band the precision policy has already reached for exponent
// notation; re-expanding it printed a screenful of zeros in a column sized for a figure.
describe('a metric value outside the decimal band', () => {
  it('keeps the exponent form rather than expanding it', () => {
    const columns = buildSummaryColumns({
      summary: {
        sparkline_metric: null,
        columns: [{ code: 'cells', name: 'Cells', aggregation: 'max', unit: null }],
        runs: [],
      },
      byRun: new Map([
        [
          'run-1',
          entry(1, { metrics: [{ code: 'cells', aggregation: 'max', value: 1.2e7 }] }),
        ],
      ]),
      loading: false,
      metricColumns: [{ code: 'cells', aggregation: 'max' }],
    });
    renderWithProviders(
      <RunsTable runs={[run(1)]} onSelectionChange={vi.fn()} groupBy="none" runColumns={columns.runColumns}
      metricColumns={columns.metricTableColumns} />
    );

    expect(metricCell(dataRows()[0], 'Cells')).toHaveTextContent('1.2e7');
  });
});

describe('the header cell', () => {
  // The whole header, unit included, on the cell itself — the DS writes a metric column
  // as `Metric unit · aggregation`, and a title on the clipped span alone is offered only
  // over the clipped span.
  it('carries the full label, unit included, as its title', () => {
    renderTable([run(1)], [entry(1)]);

    const header = screen.getByRole('columnheader', { name: /Titer/ });
    expect(header).toHaveAttribute('title', 'Titer g/L · last');
    expect(header.querySelector('span[title]')).toBeNull();
    expect(screen.getByRole('columnheader', { name: /trend/ })).toHaveAttribute(
      'title',
      'Viable cell density trend'
    );
  });

  it('names the column, unit included, on the control that removes it', () => {
    const byRun = new Map([[entry(1).run_id, entry(1)]]);
    const columns = buildSummaryColumns({
      summary: { ...RESPONSE, runs: [entry(1)] },
      byRun,
      loading: false,
      metricColumns: [{ code: 'titer', aggregation: 'last' }],
      onRemoveColumn: vi.fn(),
    });
    renderWithProviders(
      <RunsTable
        runs={[run(1)]}
        onSelectionChange={vi.fn()}
        groupBy="none"
        runColumns={columns.runColumns}
        metricColumns={columns.metricTableColumns}
      />
    );

    const remove = screen.getByRole('button', { name: 'Remove the Titer g/L · last column' });
    expect(remove).toHaveAttribute('title', 'Remove column');
  });
});

// "At 375 seven columns and an 808 min-width scroll the same way." A column that is only
// hidden still costs the container its width, so the droppable ones are not built.
describe('the table below the mobile breakpoint', () => {
  function atWidth(width: number, body: () => void) {
    const original = window.innerWidth;
    Object.defineProperty(window, 'innerWidth', { value: width, writable: true });
    try {
      body();
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: original, writable: true });
    }
  }

  it('drops the trend column, and the table narrows by its width', () => {
    let wide = 0;
    atWidth(1440, () => {
      const { unmount } = renderTable([run(1)], [entry(1)]);
      wide = Number(screen.getByRole('table').style.minWidth.replace('px', ''));
      expect(screen.getByRole('columnheader', { name: /trend/ })).toBeInTheDocument();
      unmount();
    });

    atWidth(375, () => {
      renderTable([run(1)], [entry(1)]);
      expect(screen.queryByRole('columnheader', { name: /trend/ })).toBeNull();
      // The trend column is 80 wide, and nothing else moves.
      const narrow = Number(screen.getByRole('table').style.minWidth.replace('px', ''));
      expect(wide - narrow).toBe(80);
    });
  });
});

type ResizeCallback = (entries: { contentRect: { width: number } }[]) => void;

// The viewport is only a proxy. Beside the expanded sidebar a wide viewport can leave the
// scrollport narrower than a phone's, and the trend goes by the scrollport.
describe('the table in a narrow container', () => {
  const callbacks: ResizeCallback[] = [];
  const originalWidth = window.innerWidth;
  const resize = (width: number) =>
    act(() => {
      for (const callback of callbacks) callback([{ contentRect: { width } }]);
    });

  beforeEach(() => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(callback: ResizeCallback) {
          callbacks.push(callback);
        }
        observe() {}
        unobserve() {}
        disconnect() {}
      }
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    callbacks.length = 0;
    Object.defineProperty(window, 'innerWidth', { value: originalWidth, writable: true });
  });

  it('drops the trend when the scrollport is narrow, whatever the viewport says', () => {
    Object.defineProperty(window, 'innerWidth', { value: 800, writable: true });
    renderTable([run(1)], [entry(1)]);
    expect(screen.getByRole('columnheader', { name: /trend/ })).toBeInTheDocument();

    resize(NARROW_CONTAINER_WIDTH - 1);
    expect(screen.queryByRole('columnheader', { name: /trend/ })).toBeNull();

    resize(NARROW_CONTAINER_WIDTH);
    expect(screen.getByRole('columnheader', { name: /trend/ })).toBeInTheDocument();
  });

  it('keeps the trend in a wide scrollport even on a narrow viewport', () => {
    Object.defineProperty(window, 'innerWidth', { value: 375, writable: true });
    renderTable([run(1)], [entry(1)]);
    expect(screen.queryByRole('columnheader', { name: /trend/ })).toBeNull();

    resize(733);
    expect(screen.getByRole('columnheader', { name: /trend/ })).toBeInTheDocument();
  });

  // A collapsed or not-yet-laid-out box reports 0; that is "not measured", not "no room".
  it('leaves the viewport answering while the scrollport reports no width', () => {
    Object.defineProperty(window, 'innerWidth', { value: 1440, writable: true });
    renderTable([run(1)], [entry(1)]);

    resize(0);
    expect(screen.getByRole('columnheader', { name: /trend/ })).toBeInTheDocument();
  });
});
