import { QueryClientProvider, useQuery } from '@tanstack/react-query';
import { screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { PLATE, splitOutcome } from '@/lib/validation/__tests__/source-file-fixtures';
import { SourceFileSplitSchema } from '@/lib/validation/source-file-splits.schema';
import { SplitOutcome } from '../layout-review-split-outcome';

function Outcome({ read }: { read: unknown }) {
  const outcome = useQuery({
    queryKey: ['source-file-split'],
    queryFn: () => SourceFileSplitSchema.parse(read),
  });
  return <SplitOutcome outcome={outcome} />;
}

it('shows each of 96 series with its run and outcome, failures grouped by reason', async () => {
  const failed = {
    B03: 'layout_cell_invalid',
    C07: 'layout_cell_invalid',
    H12: 'layout_no_records',
  };
  await renderAt(
    '/',
    <QueryClientProvider client={createTestQueryClient()}>
      <Outcome read={splitOutcome(PLATE, failed)} />
    </QueryClientProvider>
  );

  const failures = within(await screen.findByRole('region', { name: 'Failed series' }));
  const reasons = failures.getAllByRole('listitem');
  expect(reasons.map((reason) => reason.textContent)).toEqual([
    'Layout cell invalid · 2B03, C07',
    'Layout no records · 1H12',
  ]);
  const rows = within(screen.getByRole('table', { name: 'Series outcomes' })).getAllByRole('row');
  expect(rows).toHaveLength(97);
  expect(within(rows[15]).getByText('Cell C9 of B03 is not a number')).toBeVisible();
  expect(within(rows[16]).getByRole('link', { name: 'plate B04' })).toHaveAttribute(
    'href',
    expect.stringMatching(/^\/runs\//)
  );
});
