import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { list: vi.fn(), facets: vi.fn() },
}));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
}));

import { runsAPI } from '@/lib/api/endpoints/runs';
import type { RunSummary } from '@/lib/validation/runs.schema';
import { AddRunsSheet } from '../components/add-runs-sheet';
import type { CohortRun } from '../components/cohort-strip';

/**
 * The cap is never a hard stop.
 *
 * A full cohort could have disabled the list, which is the shape that makes a reader
 * count chips to work out why nothing responds. Instead the results stay live, every row
 * offers "Swap in", and picking one asks which run it should replace — so the answer to
 * "can I look at this run" is always yes, at the price of naming what it displaces.
 */
const CAP = 3;

function run(index: number): RunSummary {
  return {
    id: `run-${index}`,
    name: `run_100${index}`,
    status: 'completed',
    created_at: '2026-08-18T00:00:00Z',
    run_start_ts_utc: '2026-08-18T00:00:00Z',
    duration_hours: 48,
    program: 'FP-MAB-411',
    site: 'Singapore MSAT',
  } as RunSummary;
}

const LIBRARY = [run(1), run(2), run(3), run(4)];

function cohortOf(count: number): CohortRun[] {
  return LIBRARY.slice(0, count).map((entry, index) => ({
    id: String(entry.id),
    name: entry.name,
    slot: index,
    failed: false,
  }));
}

function renderSheet(cohort: CohortRun[], onApply = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <AddRunsSheet
        open={true}
        onOpenChange={vi.fn()}
        cohort={cohort}
        cap={CAP}
        onApply={onApply}
      />
    </QueryClientProvider>
  );
  return onApply;
}

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.scrollIntoView = () => undefined;
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(runsAPI.list).mockResolvedValue({
    runs: LIBRARY,
    total: LIBRARY.length,
    limit: 50,
    offset: 0,
  } as never);
  vi.mocked(runsAPI.facets).mockResolvedValue({
    total: LIBRARY.length,
    facets: {
      program: { buckets: [{ value: 'FP-MAB-411', count: 4 }], missing_count: 0 },
      site: { buckets: [{ value: 'Singapore MSAT', count: 4 }], missing_count: 0 },
    },
  } as never);
});

async function rows() {
  return await screen.findAllByTestId('run-result-row');
}

describe('the cohort cap', () => {
  it('says nothing about a cap below it', async () => {
    renderSheet(cohortOf(2));
    await rows();

    expect(screen.queryByTestId('cohort-cap-line')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Swap in' })).not.toBeInTheDocument();
  });

  it('states the cap in words once the draft is full', async () => {
    renderSheet(cohortOf(CAP));
    await rows();

    expect(screen.getByTestId('cohort-cap-line')).toHaveTextContent(
      `${CAP} of ${CAP} — remove a run to add another`
    );
  });

  // The list stays live: a disabled one leaves the reader working out why.
  it('keeps every result readable at the cap, each offering Swap in', async () => {
    renderSheet(cohortOf(CAP));

    expect(await rows()).toHaveLength(LIBRARY.length);
    expect(screen.getAllByRole('button', { name: 'Swap in' })).toHaveLength(LIBRARY.length - CAP);
  });

  // The 13th cannot be added silently — the only way past the cap is naming what it drops.
  it('asks which run to drop rather than adding one over the cap', async () => {
    const user = userEvent.setup();
    const onApply = renderSheet(cohortOf(CAP));
    await rows();

    await user.click(screen.getByRole('button', { name: 'Swap in' }));

    const picker = screen.getByTestId('swap-picker');
    expect(picker).toHaveTextContent('Which run should run_1004 replace?');
    // Every run in the draft is offered, and nothing has been applied yet.
    expect(
      within(picker)
        .getAllByRole('button')
        .map((button) => button.textContent)
    ).toEqual(['run_1001', 'run_1002', 'run_1003', 'Cancel']);
    expect(onApply).not.toHaveBeenCalled();
  });

  it('swaps the named run out, keeping the cohort at the cap', async () => {
    const user = userEvent.setup();
    const onApply = renderSheet(cohortOf(CAP));
    await rows();

    await user.click(screen.getByRole('button', { name: 'Swap in' }));
    await user.click(
      within(screen.getByTestId('swap-picker')).getByRole('button', { name: 'run_1002' })
    );
    await user.click(screen.getByTestId('apply-cohort'));

    // In place, not appended: the swapped-in run takes the slot the dropped one had.
    expect(onApply).toHaveBeenCalledWith(['run-1', 'run-4', 'run-3']);
  });

  it('leaves the draft alone when the swap is cancelled', async () => {
    const user = userEvent.setup();
    renderSheet(cohortOf(CAP));
    await rows();

    await user.click(screen.getByRole('button', { name: 'Swap in' }));
    await user.click(
      within(screen.getByTestId('swap-picker')).getByRole('button', { name: 'Cancel' })
    );

    expect(screen.queryByTestId('swap-picker')).not.toBeInTheDocument();
    // Nothing was staged, so there is nothing to apply — the cap line is back instead.
    expect(screen.getByTestId('apply-cohort')).toBeDisabled();
    expect(screen.getByTestId('cohort-cap-line')).toBeInTheDocument();
  });
});

describe('the run library behind the sheet', () => {
  it('debounces the search rather than asking on every keystroke', async () => {
    const user = userEvent.setup();
    renderSheet(cohortOf(1));
    await rows();
    const before = vi.mocked(runsAPI.list).mock.calls.length;

    await user.type(screen.getByTestId('add-runs-search'), 'clean');

    // Five keystrokes are one question, once the reader stops typing.
    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.length).toBeLessThanOrEqual(before + 1)
    );
    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.at(-1)?.[0]).toMatchObject({ search: 'clean' })
    );
  });

  it('says so when the library cannot be read, rather than showing an empty list', async () => {
    vi.mocked(runsAPI.list).mockRejectedValue(new Error('Network error'));
    renderSheet(cohortOf(1));

    expect(await screen.findByText(/Network error/)).toBeInTheDocument();
  });

  it('says the search matched nothing, rather than drawing nothing', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [],
      total: 0,
      limit: 50,
      offset: 0,
    } as never);
    renderSheet(cohortOf(1));

    expect(await screen.findByText('No run matches these filters.')).toBeInTheDocument();
  });
});
