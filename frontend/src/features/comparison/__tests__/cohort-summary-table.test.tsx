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
  quality: CohortSample['quality'] = 'good'
): CohortSample {
  return cohortSample({
    observationOrigin: fixtureOrigin(rowIndex),
    hours,
    timeHours: hours,
    value,
    quality,
  });
}

function panel(samples: CohortSample[]): CohortPanel {
  return runAPanel({ code: 'titer', name: 'Titer', unit: 'g/L' }, samples, [0, 3]);
}

function summaryCell(samples: CohortSample[], column: CompareColumn, header: string): HTMLElement {
  render(
    <CohortSummaryTable
      cohort={[{ id: 'run-a', name: 'Run A', slot: 0 }]}
      runsById={new Map()}
      panels={[panel(samples)]}
      metricOptions={[{ code: 'titer', name: 'Titer', unit: 'g/L' }]}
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
