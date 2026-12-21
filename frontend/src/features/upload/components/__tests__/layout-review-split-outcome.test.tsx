import { QueryClientProvider, useQuery } from '@tanstack/react-query';
import { fireEvent, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { PLATE, splitOutcome } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import type { SourceFileSplit } from '@/lib/api/endpoints/source-files';
import { SplitOutcome } from '../layout-review-split-outcome';

function Outcome({ read }: { read: SourceFileSplit | (() => Promise<SourceFileSplit>) }) {
  const outcome = useQuery({
    queryKey: ['source-file-split'],
    queryFn: typeof read === 'function' ? read : async () => read,
  });
  return <SplitOutcome outcome={outcome} />;
}

it('shows why the outcome failed to load and reads it again on retry', async () => {
  const read = vi
    .fn<() => Promise<SourceFileSplit>>()
    .mockRejectedValueOnce(new Error('Split outcome unavailable'))
    .mockResolvedValue(splitOutcome(PLATE, {}));
  await renderAt(
    '/',
    <QueryClientProvider client={createTestQueryClient()}>
      <Outcome read={read} />
    </QueryClientProvider>
  );

  expect(await screen.findByText('Split outcome unavailable')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('table', { name: 'Series outcomes' })).toBeVisible();
});

it('shows one file note for a workbook split into several runs', async () => {
  const outcome: SourceFileSplit = {
    ...splitOutcome(['A01', 'A02'], {}),
    filename: 'plate.xlsx',
    excel_time_rows: [2, 5],
  };
  await renderAt(
    '/',
    <QueryClientProvider client={createTestQueryClient()}>
      <Outcome read={outcome} />
    </QueryClientProvider>
  );

  const note = await screen.findByText(/less than 1 millisecond apart/);
  expect(note).toHaveTextContent('Rows 2 and 5 in plate.xlsx');
  expect(note).toHaveTextContent('CSV or ISO-8601 text');
});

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
