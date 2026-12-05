import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { ingestionListItem } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { IngestionJobListItem } from '@/lib/api/endpoints/ingestions';
import { NeedsAttention } from '../needs-attention';

function failedJob(
  id: string,
  overrides: Partial<IngestionJobListItem> = {}
): IngestionJobListItem {
  return ingestionListItem({
    id,
    data_source_id: `ds-${id}`,
    status: 'failed',
    created_at: '2026-08-15T12:00:00Z',
    run_id: `run-${id}`,
    run_name: `Run ${id}`,
    filename: `${id}.csv`,
    ...overrides,
  });
}

interface FlaggedRun {
  id: string;
  name: string;
  quality: { good: number; suspect: number; bad: number } | null;
}

const mocks = vi.hoisted(() => ({
  attention: {
    failedIngestions: [] as IngestionJobListItem[],
    failedTotal: 0,
    flaggedRuns: [] as FlaggedRun[],
    flaggedTotal: 0,
    isLoading: false,
    isError: false,
    error: null as unknown,
    refetch: vi.fn(),
  },
}));

vi.mock('@/features/dashboard/hooks/use-dashboard-data', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/dashboard/hooks/use-dashboard-data')>()),
  useNeedsAttention: () => mocks.attention,
}));

beforeEach(() => {
  mocks.attention = {
    failedIngestions: [],
    failedTotal: 0,
    flaggedRuns: [],
    flaggedTotal: 0,
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  };
});

describe('NeedsAttention', () => {
  it('says what it checked when nothing failed and nothing is flagged', async () => {
    await renderAt('/', <NeedsAttention />);

    expect(screen.getByText('No failed ingestions or flagged runs')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /Flagged runs/ })).toBeNull();
  });

  it('lists failed ingestions without a flagged section when no run is flagged', async () => {
    mocks.attention.failedIngestions = [
      failedJob('a'),
      failedJob('b', { filename: '', run_name: 'Fed-batch B' }),
    ];
    mocks.attention.failedTotal = 7;
    await renderAt('/', <NeedsAttention />);

    const section = screen.getByRole('heading', { name: /Failed ingestions/ }).closest('section');
    if (!section) throw new Error('no failed-ingestion section');
    expect(
      within(section)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['a.csvRun a', 'Fed-batch B']);
    expect(within(section).getByRole('link', { name: '5 more' })).toHaveAttribute(
      'href',
      '/data-library'
    );
    expect(screen.queryByRole('heading', { name: /Flagged runs/ })).toBeNull();
    expect(screen.queryByText('No failed ingestions or flagged runs')).toBeNull();
  });

  it('links flagged runs and their point counts to Quality', async () => {
    mocks.attention.flaggedRuns = [
      { id: 'r1', name: 'Fed-batch A', quality: { good: 900, suspect: 12, bad: 1 } },
      { id: 'r2', name: 'Fed-batch B', quality: { good: 10, suspect: 1, bad: 3 } },
    ];
    mocks.attention.flaggedTotal = 2;
    await renderAt('/', <NeedsAttention />);

    const links = screen.getAllByRole('link');
    expect(links.map((link) => [link.getAttribute('href'), link.textContent])).toEqual([
      ['/runs/r1?tab=quality', 'Fed-batch A12 suspect points, 1 bad point'],
      ['/runs/r2?tab=quality', 'Fed-batch B1 suspect point, 3 bad points'],
    ]);
  });

  it('links the flagged runs beyond the listed five to the library filtered to flagged runs', async () => {
    mocks.attention.flaggedRuns = ['r1', 'r2', 'r3', 'r4', 'r5'].map((id) => ({
      id,
      name: `Run ${id}`,
      quality: { good: 10, suspect: 1, bad: 0 },
    }));
    mocks.attention.flaggedTotal = 22;
    await renderAt('/', <NeedsAttention />);

    const section = screen.getByRole('heading', { name: /Flagged runs/ }).closest('section');
    if (!section) throw new Error('no flagged-run section');
    expect(within(section).getByRole('link', { name: '17 more' })).toHaveAttribute(
      'href',
      '/runs?flagged=true'
    );
  });

  it('offers a retry when the lists fail to load', async () => {
    mocks.attention.isError = true;
    mocks.attention.error = new Error('Ingestions unreachable');
    await renderAt('/', <NeedsAttention />);

    expect(screen.getByText('Ingestions unreachable')).toBeInTheDocument();
    expect(screen.queryByText('No failed ingestions or flagged runs')).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(mocks.attention.refetch).toHaveBeenCalledTimes(1);
  });
});
