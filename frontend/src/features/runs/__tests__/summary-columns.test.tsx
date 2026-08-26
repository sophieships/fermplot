import { screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { RunSummaryEntry, RunSummaryResponse } from '@/lib/validation/runs.schema';
import { RunsTable } from '../components/runs-table';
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
    metrics: [{ code: 'titer', aggregation: 'last', value: 14.82, unit: 'g/L' }],
    ...overrides,
  };
}

const RESPONSE: RunSummaryResponse = {
  sparkline_metric: null,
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
      extraColumns={columns}
    />
  );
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
    expect(within(dataRows()[0]).getAllByRole('cell')[3]).toHaveTextContent('14.82');
    expect(within(dataRows()[0]).getAllByRole('cell')[3]).not.toHaveTextContent('g/L');
  });

  it('leaves an em dash with a reason where a run has no value', () => {
    renderTable(
      [run(1)],
      [entry(1, { metrics: [{ code: 'titer', aggregation: 'last', value: null }] })]
    );

    const cell = within(dataRows()[0]).getAllByRole('cell')[3];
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

    expect(within(dataRows()[0]).getAllByRole('cell')[3]).toHaveTextContent('14.82');
    expect(within(dataRows()[1]).getAllByRole('cell')[3]).toHaveTextContent('4.00');
  });
});
