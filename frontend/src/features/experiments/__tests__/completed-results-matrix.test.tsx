import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { MatrixTable } from '../components/results-matrix';
import { emptyMatrixSelection } from '../hooks/use-study-results';
import { cell, ids, run, study } from './study-results-fixtures';

it('shows the retained value while a completed experiment recomputes it', () => {
  const projection = study({
    rows: [
      run({
        cells: [
          cell({
            freshness: 'stale',
            refresh: { dependency_digest: 'd'.repeat(64), status: 'running', job_id: ids.job },
          }),
        ],
      }),
    ],
  });
  render(<MatrixTable study={projection} selection={emptyMatrixSelection(50)} completed />);
  const row = screen.getByRole('row', { name: /Run A/ });
  expect(row).toHaveTextContent('13.5 frozen g/L');
  expect(row).toHaveTextContent('Recomputing');
});
