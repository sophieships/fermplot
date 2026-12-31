import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { dataRows, renderWithProviders } from '@/__tests__/test-utils';
import type { RunSummaryEntry, RunSummaryResponse } from '@/lib/api/endpoints/runs';
import { RunStatus } from '@/lib/run-status';
import { type RunView } from '@/lib/run-types';
import { RunsTable } from '../components/runs-table';
import { NARROW_CONTAINER_WIDTH } from '../lib/narrow-container';
import { buildSummaryColumns } from '../lib/summary-columns';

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

type SummaryMetric = NonNullable<RunSummaryEntry['metrics']>[number];

function summaryMetric(overrides: Partial<SummaryMetric> = {}): SummaryMetric {
  return {
    unit: null,
    tie_count: null,
    series_count: 1,
    unavailable_reason: null,
    excluded_observation_count: 0,
    code: 'titer',
    aggregation: 'last',
    value: null,
    ...overrides,
  };
}

function entry(index: number, overrides: Partial<RunSummaryEntry> = {}): RunSummaryEntry {
  return {
    run_id: `run-${index}`,
    quality: { good: 100, suspect: 2, bad: 0 },
    mappings_to_review: 0,
    sparkline_series_count: 1,
    sparkline_unavailable_reason: null,
    sparkline: {
      times: [0, 1, 2, 3],
      values: [1, 4, 2, 9],
      original_point_count: 400,
    },
    metrics: [summaryMetric({ value: 14.82, unit: 'g/L' })],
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

function metricCell(row: HTMLElement, header = 'Titer'): HTMLElement {
  const headers = screen.getAllByRole('columnheader');
  const index = headers.findIndex((cell) => cell.textContent?.includes(header));
  return within(row).getAllByRole('cell')[index];
}

describe('summary columns', () => {
  it('shows the number of skipped readings with the reported value', async () => {
    await renderTable(
      [run(1)],
      [entry(1, { metrics: [summaryMetric({ value: 14.82, skipped_readings: 2 })] })]
    );
    const result = metricCell(dataRows()[0]);
    expect(result).toHaveTextContent('14.82');
    expect(result).toHaveTextContent('2 skipped');
  });

  it('explains a missing final reading without substituting an earlier result', async () => {
    await renderTable(
      [run(1)],
      [entry(1, { metrics: [summaryMetric({ value: null, skipped_readings: 1 })] })]
    );
    expect(metricCell(dataRows()[0])).toHaveTextContent('Last reading missing · 1 skipped');
  });

  it('names the metric, its unit and its aggregation in the header', async () => {
    await renderTable([run(1)], [entry(1)]);

    const header = screen.getByRole('columnheader', { name: /Titer/ });
    expect(header).toHaveTextContent('Titer');
    expect(header).toHaveTextContent('g/L');
    expect(header).toHaveTextContent('last');
    expect(metricCell(dataRows()[0])).toHaveTextContent('14.82');
    expect(metricCell(dataRows()[0])).not.toHaveTextContent('g/L');
  });

  it.each([
    [
      [-0.49999, 1000],
      ['-0.5', '1000'],
      [null, '.0'],
    ],
    [
      [4.1234, 999.96],
      ['4.1', '1000'],
      [null, '.0'],
    ],
    [
      [0.0123, 1234.5],
      ['0.01', '1235'],
      [null, '.00'],
    ],
    [
      [24.65, 22.8],
      ['24.65', '22.80'],
      [null, null],
    ],
  ])(
    'keeps small values of %j and lines their points up with blank space',
    async (values, texts, blanks) => {
      await renderTable(
        values.map((_, index) => run(index)),
        values.map((value, index) => entry(index, { metrics: [summaryMetric({ value })] }))
      );
      const cells = values.map((_, index) =>
        metricCell(screen.getByRole('row', { name: new RegExp(`Run ${index}`) }))
      );
      expect(cells.map((cell) => cell.textContent)).toEqual(texts);
      expect(
        cells.map((cell) => cell.querySelector('[data-blank]')?.getAttribute('data-blank') ?? null)
      ).toEqual(blanks);
    }
  );

  it('puts the reader’s metric columns after Duration', async () => {
    await renderTable([run(1)], [entry(1)]);

    const headers = screen
      .getAllByRole('columnheader')
      .map((header) => header.textContent?.trim() ?? '');
    expect(headers).toHaveLength(10);
    expect(headers[3]).toContain('Quality');
    expect(headers[4]).toContain('trend');
    expect(headers[5]).toContain('Operation mode');
    expect(headers[6]).toContain('Started');
    expect(headers[7]).toContain('Duration');
    expect(headers[8]).toContain('Titer');
    expect(headers[9]).toContain('Row actions');
  });
  it('names the resolved headline metric in the trend header', async () => {
    await renderTable([run(1)], [entry(1)]);

    expect(
      screen.getByRole('columnheader', { name: 'Viable cell density trend' })
    ).toBeInTheDocument();
  });

  it('shows the quality glyph and its count, never colour alone', async () => {
    const { router } = await renderTable([run(1)], [entry(1)]);

    const cell = within(dataRows()[0]).getAllByRole('cell')[3];
    expect(cell).toHaveTextContent('2 suspect');
    expect(cell).toHaveTextContent('0 bad');
    expect(cell).toHaveTextContent('!');
    await userEvent.click(within(cell).getByRole('link', { name: /2 suspect.*0 bad/ }));
    expect(router.state.location.href).toBe('/runs/run-1?tab=quality');
  });

  it('reads No flags when a run has no suspect or bad measurements', async () => {
    await renderTable([run(1)], [entry(1, { quality: { good: 100, suspect: 0, bad: 0 } })]);

    expect(within(dataRows()[0]).getAllByRole('cell')[3]).toHaveTextContent('No flags');
  });

  it('says why a run has no measurements instead of counting to zero', async () => {
    await renderTable(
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

  it('leaves an em dash with a reason where a run has no value', async () => {
    await renderTable(
      [run(1)],
      [
        entry(1, {
          metrics: [summaryMetric()],
        }),
      ]
    );

    const cell = metricCell(dataRows()[0]);
    expect(cell).toHaveTextContent('—');
    expect(within(cell).getByTitle('No Titer recorded for this run.')).toBeInTheDocument();
  });

  it('withholds a multi-acquisition summary and explains the full eligible count', async () => {
    await renderTable(
      [run(1)],
      [
        entry(1, {
          metrics: [
            summaryMetric({
              series_count: 2,
              unavailable_reason: 'multiple_series',
              excluded_observation_count: 4,
            }),
          ],
          sparkline: null,
          sparkline_series_count: 2,
          sparkline_unavailable_reason: 'multiple_series',
        }),
      ]
    );
    const cell = metricCell(dataRows()[0]);
    expect(cell).toHaveTextContent('2 series');
    expect(within(cell).getByTitle(/2 eligible scientific series/)).toHaveAttribute(
      'aria-label',
      expect.stringContaining('4 observations withheld by eligibility')
    );
  });

  it('says the final value is tied when readings share the final time', async () => {
    await renderTable(
      [run(1)],
      [
        entry(1, {
          metrics: [summaryMetric({ tie_count: 2 })],
        }),
      ]
    );
    const cell = metricCell(dataRows()[0]);
    expect(cell).toHaveTextContent(/^2 tied$/);
    expect(within(cell).getByTitle('2 readings share the final time.')).toBeInTheDocument();
  });

  it('lines up a column of figures at the precision the instruments recorded', async () => {
    await renderTable(
      [run(1), run(2)],
      [
        entry(1, {
          metrics: [summaryMetric({ value: 14.82 })],
        }),
        entry(2, {
          metrics: [summaryMetric({ value: 4.0 })],
        }),
      ]
    );

    expect(metricCell(dataRows()[0])).toHaveTextContent('14.82');
    expect(metricCell(dataRows()[1])).toHaveTextContent('4.00');
  });

  it('says "No flags so far" while a run is still running', async () => {
    await renderTable(
      [run(1, { status: RunStatus.RUNNING })],
      [entry(1, { quality: { good: 100, suspect: 0, bad: 0 } })]
    );

    expect(within(dataRows()[0]).getAllByRole('cell')[3]).toHaveTextContent('No flags so far');
  });

  it('draws fifty sparklines as inline SVG and no canvases at all', async () => {
    const runs = Array.from({ length: 50 }, (_, index) => run(index));
    const entries = runs.map((_, index) => entry(index));
    const { container } = await renderTable(runs, entries);

    expect(dataRows()).toHaveLength(50);
    expect(container.querySelectorAll('tbody svg[role="img"]')).toHaveLength(50);
    expect(container.querySelectorAll('canvas')).toHaveLength(0);
  });

  it('says what the trend is a trend of, for a reader who cannot see it', async () => {
    await renderTable([run(1)], [entry(1)]);

    expect(
      screen.getByRole('img', {
        name: 'Viable cell density in 10⁶ cells/mL trend over 400 readings',
      })
    ).toBeInTheDocument();
  });
});

describe('a metric column the summary has not resolved yet', () => {
  it('humanises the code rather than printing it', async () => {
    const columns = buildSummaryColumns({
      summary: { sparkline_metric: null, columns: [], runs: [] },
      byRun: new Map(),
      loading: false,
      metricColumns: [{ code: 'glucose_delivered', aggregation: 'mean' }],
    });
    await renderWithProviders(
      <RunsTable
        runs={[run(1)]}
        onSelectionChange={vi.fn()}
        groupBy="none"
        runColumns={columns.runColumns}
        metricColumns={columns.metricTableColumns}
      />
    );

    expect(screen.getByRole('columnheader', { name: /Glucose delivered/ })).toBeInTheDocument();
    expect(screen.queryByText('glucose_delivered')).not.toBeInTheDocument();
  });
});

describe('a page whose summary has not been asked for yet', () => {
  it('reads as loading, not as a failure', async () => {
    const columns = buildSummaryColumns({
      summary: undefined,
      byRun: new Map(),
      loading: true,
      metricColumns: [{ code: 'titer', aggregation: 'last' }],
    });
    const { container } = await renderWithProviders(
      <RunsTable
        runs={[run(1)]}
        onSelectionChange={vi.fn()}
        groupBy="none"
        runColumns={columns.runColumns}
        metricColumns={columns.metricTableColumns}
      />
    );

    expect(container.querySelectorAll('[title="The run summary could not be read."]')).toHaveLength(
      0
    );
    expect(within(dataRows()[0]).getAllByRole('cell')[3]).not.toHaveTextContent('—');
  });

  it('says so plainly once the summary has answered and the run is not in it', async () => {
    const columns = buildSummaryColumns({
      summary: { sparkline_metric: null, columns: [], runs: [] },
      byRun: new Map(),
      loading: false,
      metricColumns: [{ code: 'titer', aggregation: 'last' }],
    });
    await renderWithProviders(
      <RunsTable
        runs={[run(1)]}
        onSelectionChange={vi.fn()}
        groupBy="none"
        runColumns={columns.runColumns}
        metricColumns={columns.metricTableColumns}
      />
    );

    expect(within(dataRows()[0]).getAllByTitle('The run summary could not be read.')).toHaveLength(
      2
    );
  });
});

describe('a metric value outside the decimal band', () => {
  it('keeps the exponent form rather than expanding it', async () => {
    const columns = buildSummaryColumns({
      summary: {
        sparkline_metric: null,
        columns: [{ code: 'cells', name: 'Cells', aggregation: 'max', unit: null }],
        runs: [],
      },
      byRun: new Map([
        [
          'run-1',
          entry(1, {
            metrics: [summaryMetric({ code: 'cells', aggregation: 'max', value: 1.2e7 })],
          }),
        ],
      ]),
      loading: false,
      metricColumns: [{ code: 'cells', aggregation: 'max' }],
    });
    await renderWithProviders(
      <RunsTable
        runs={[run(1)]}
        onSelectionChange={vi.fn()}
        groupBy="none"
        runColumns={columns.runColumns}
        metricColumns={columns.metricTableColumns}
      />
    );

    expect(metricCell(dataRows()[0], 'Cells')).toHaveTextContent('1.2e7');
  });
});

describe('the header cell', () => {
  it('carries the full label, unit included, as its title', async () => {
    await renderTable([run(1)], [entry(1)]);

    const header = screen.getByRole('columnheader', { name: /Titer/ });
    expect(header).toHaveAttribute('title', 'Titer g/L · last');
    expect(header.querySelector('span[title]')).toBeNull();
    expect(screen.getByRole('columnheader', { name: /trend/ })).toHaveAttribute(
      'title',
      'Viable cell density trend'
    );
  });

  it('names the column, unit included, on the control that removes it', async () => {
    const byRun = new Map([[entry(1).run_id, entry(1)]]);
    const columns = buildSummaryColumns({
      summary: { ...RESPONSE, runs: [entry(1)] },
      byRun,
      loading: false,
      metricColumns: [{ code: 'titer', aggregation: 'last' }],
      onRemoveColumn: vi.fn(),
    });
    await renderWithProviders(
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

describe('the table below the mobile breakpoint', () => {
  async function atWidth(width: number, body: () => Promise<void>) {
    const original = window.innerWidth;
    Object.defineProperty(window, 'innerWidth', { value: width, writable: true });
    try {
      await body();
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: original, writable: true });
    }
  }

  it('drops the trend column, and the table narrows by its width', async () => {
    let wide = 0;
    await atWidth(1440, async () => {
      const { unmount } = await renderTable([run(1)], [entry(1)]);
      wide = Number(screen.getByRole('table').style.minWidth.replace('px', ''));
      expect(screen.getByRole('columnheader', { name: /trend/ })).toBeInTheDocument();
      unmount();
    });

    await atWidth(375, async () => {
      await renderTable([run(1)], [entry(1)]);
      expect(screen.queryByRole('columnheader', { name: /trend/ })).toBeNull();
      const narrow = Number(screen.getByRole('table').style.minWidth.replace('px', ''));
      expect(wide - narrow).toBe(80);
    });
  });
});

type ResizeCallback = (entries: { contentRect: { width: number } }[]) => void;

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

  it('drops the trend when the card is narrow, whatever the viewport says', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 800, writable: true });
    await renderTable([run(1)], [entry(1)]);
    expect(screen.getByRole('columnheader', { name: /trend/ })).toBeInTheDocument();

    resize(NARROW_CONTAINER_WIDTH - 1);
    expect(screen.queryByRole('columnheader', { name: /trend/ })).toBeNull();

    resize(NARROW_CONTAINER_WIDTH);
    expect(screen.getByRole('columnheader', { name: /trend/ })).toBeInTheDocument();
  });

  it('keeps the trend in a wide card even on a narrow viewport', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 375, writable: true });
    await renderTable([run(1)], [entry(1)]);
    expect(screen.queryByRole('columnheader', { name: /trend/ })).toBeNull();

    resize(733);
    expect(screen.getByRole('columnheader', { name: /trend/ })).toBeInTheDocument();
  });

  it('leaves the viewport answering while the card reports no width', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 1440, writable: true });
    await renderTable([run(1)], [entry(1)]);

    resize(0);
    expect(screen.getByRole('columnheader', { name: /trend/ })).toBeInTheDocument();
  });
});
