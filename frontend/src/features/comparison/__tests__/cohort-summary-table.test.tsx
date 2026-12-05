import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { fixtureOrigin } from '@/lib/validation/__tests__/series-fixtures';
import { CohortSummaryTable } from '../components/cohort-summary-table';
import type { CohortPanel, CohortSample } from '../lib/compare-cohort';
import type { CompareColumn } from '../lib/compare-summary';
import { cohortSample, runAPanel } from './cohort-panel-fixtures';

function sample(
  hours: number,
  value: number,
  rowIndex: number,
  quality: CohortSample['quality'] = 'good',
  chartHours = hours
): CohortSample {
  return cohortSample({
    observationOrigin: fixtureOrigin(rowIndex),
    hours: chartHours,
    timeHours: hours,
    sourceTimeHours: hours,
    value,
    quality,
  });
}

function panel(samples: CohortSample[]): CohortPanel {
  return runAPanel({ code: 'titer', name: 'Titer', unit: 'g/L' }, samples, [0, 3]);
}

function summaryCell(samples: CohortSample[], column: CompareColumn, header: string): HTMLElement {
  const metrics = [{ code: 'titer', name: 'Titer', unit: 'g/L' }];
  render(
    <CohortSummaryTable
      cohort={[{ id: 'run-a', name: 'Run A', slot: 0, dash: 0, condition: null }]}
      runsById={new Map()}
      panels={[panel(samples)]}
      metricOptions={metrics}
      plottedMetrics={metrics}
      columns={[column]}
      onColumnsChange={vi.fn()}
      slotColor={() => '#000'}
      failedRunIds={new Set()}
      seriesCounts={new Map([[JSON.stringify(['run-a', 'titer']), 1]])}
    />
  );
  const headers = screen.getAllByRole('columnheader');
  const index = headers.findIndex((cell) => cell.textContent?.includes(header));
  const row = screen.getAllByRole('row')[1];
  return within(row).getAllByRole('cell')[index];
}

const LAST: CompareColumn = { metricCode: 'titer', aggregation: 'last' };
const TIED = [sample(1, 0.5, 0), sample(10, 1.0, 1), sample(10, 2.0, 2)];

describe('cohort summary final value', () => {
  it('withholds the final value when two readings share the final time', () => {
    const cell = summaryCell(TIED, LAST, 'Final Titer');

    expect(cell).toHaveTextContent(/^2 tied$/);
    expect(cell).not.toHaveTextContent('1.0');
    expect(cell).not.toHaveTextContent('2.0');
  });

  it('shows the final value when one reading holds the final time', () => {
    const cell = summaryCell(
      [sample(1, 0.5, 0), sample(10, 1.0, 1), sample(12, 2.0, 2)],
      LAST,
      'Final Titer'
    );

    expect(cell).toHaveTextContent(/^2(\.0+)?$/);
  });

  it('leaves a bad reading at the final time out of the final value and its tie', () => {
    const cell = summaryCell(
      [sample(1, 0.5, 0), sample(10, 1.0, 1), sample(10, 2.0, 2, 'bad')],
      LAST,
      'Final Titer'
    );

    expect(cell).toHaveTextContent(/^1(\.0+)?$/);
  });

  it('decides the tie at the final usable time when a bad reading comes later', () => {
    const cell = summaryCell(
      [sample(10, 1.0, 0), sample(10, 2.0, 1, 'suspect'), sample(20, 3.0, 2, 'bad')],
      LAST,
      'Final Titer'
    );

    expect(cell).toHaveTextContent(/^2 tied$/);
  });

  it('keeps max on a final-time tie', () => {
    const cell = summaryCell(TIED, { metricCode: 'titer', aggregation: 'max' }, 'Max Titer');

    expect(cell).toHaveTextContent(/^2(\.0+)?$/);
  });
});

const AT_5: CompareColumn = { metricCode: 'titer', aggregation: 'at_t', atHours: 5 };
const EPOCH_HOURS = Date.parse('2026-01-01T00:00:00Z') / 3_600_000;

describe('cohort summary value at t', () => {
  it.each([
    ['inoculation', 0],
    ['induction', -3],
  ])('takes the reading nearest t hours after %s', (_anchor, offset) => {
    const samples = [
      sample(offset, 1.0, 0),
      sample(4.5 + offset, 2.0, 1),
      sample(5.4, 3.0, 2),
      sample(9, 4.0, 3),
    ];

    expect(summaryCell(samples, AT_5, 'Titer at 5 h')).toHaveTextContent(/^3(\.0+)?$/);
  });

  it('measures t from the run origin under clock alignment, not from the epoch', () => {
    const samples = [0, 5, 24].map((hours, index) =>
      sample(hours, index + 1, index, 'good', EPOCH_HOURS + hours)
    );

    expect(summaryCell(samples, AT_5, 'Titer at 5 h')).toHaveTextContent(/^2(\.0+)?$/);
  });

  it('withholds the value when two readings are equally near t', () => {
    const cell = summaryCell([sample(4, 10, 0), sample(6, 20, 1)], AT_5, 'Titer at 5 h');

    expect(cell).toHaveTextContent(/^2 tied$/);
  });
});
