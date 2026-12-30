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

  it('shows the quality glyph and its count, never colour alone', async () => {
    const { router } = await renderTable([run(1)], [entry(1)]);

    const cell = within(dataRows()[0]).getAllByRole('cell')[3];
    expect(cell).toHaveTextContent('2 suspect');
    expect(cell).toHaveTextContent('0 bad');
    expect(cell).toHaveTextContent('!');
    await userEvent.click(within(cell).getByRole('link', { name: /2 suspect.*0 bad/ }));
    expect(router.state.location.href).toBe('/runs/run-1?tab=quality');
  });

  it('reads Clean when a run has no suspect or bad measurements', async () => {
    await renderTable([run(1)], [entry(1, { quality: { good: 100, suspect: 0, bad: 0 } })]);

    expect(within(dataRows()[0]).getAllByRole('cell')[3]).toHaveTextContent('Clean');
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

  it('says "Clean so far" while a run is still running', async () => {
    await renderTable(
      [run(1, { status: RunStatus.RUNNING })],
      [entry(1, { quality: { good: 100, suspect: 0, bad: 0 } })]
    );

    expect(within(dataRows()[0]).getAllByRole('cell')[3]).toHaveTextContent('Clean so far');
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
});
