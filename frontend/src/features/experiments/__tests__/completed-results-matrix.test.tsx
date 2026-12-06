import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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

it('shows the exact change and its cause and date on focus and hover', async () => {
  const user = userEvent.setup();
  const projection = study({
    rows: [
      run({
        cells: [
          cell({
            value_change: {
              previous_outcome: 'value',
              previous_value: 13.500000000000002,
              previous_reason: null,
              new_outcome: 'value',
              new_value: 13.5,
              new_reason: null,
              causes: ['release', 'data'],
              created_at: '2025-02-19T12:00:00Z',
            },
          }),
        ],
      }),
    ],
  });
  render(<MatrixTable study={projection} selection={emptyMatrixSelection(50)} completed />);
  const mark = screen.getByText('Changed');
  mark.focus();
  const detail = /was 13\.500000000000002, now 13\.5 · Release, Run data · 19 Feb 2025/;
  expect(await screen.findByRole('tooltip')).toHaveTextContent(detail);
  await user.keyboard('{Escape}');
  await user.hover(mark);
  expect(await screen.findByRole('tooltip')).toHaveTextContent(detail);
});
