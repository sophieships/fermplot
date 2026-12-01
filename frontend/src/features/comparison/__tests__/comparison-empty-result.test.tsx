import { render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { ComparisonEmptyResult } from '../components/comparison-empty-result';
import type { ComparisonEmptyCause } from '../lib/comparison-empty-state';

function cause(runId: string): ComparisonEmptyCause {
  return {
    code: 'missing_phase',
    label: 'Missing phase',
    runId,
    runName: 'Tamminen2022_pH4_pair',
    message: 'The run has no production phase.',
    hint: null,
  };
}

it('lists the cause of each of two runs of one name', () => {
  const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);

  render(
    <ComparisonEmptyResult
      state={{
        kind: 'filtered',
        title: 'Filtered out',
        causes: [cause('run-1'), cause('run-2')],
        offerElapsed: false,
      }}
      onUseElapsed={() => undefined}
    />
  );

  const causes = within(screen.getByTestId('comparison-empty-causes')).getAllByRole('listitem');
  expect(causes).toHaveLength(2);
  expect(errors.mock.calls.flat().join(' ')).not.toMatch(/same key/);
  errors.mockRestore();
});
