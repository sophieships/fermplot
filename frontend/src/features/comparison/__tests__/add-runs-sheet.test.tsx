import { createTestQueryClient } from '@/__tests__/query-client';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { list: vi.fn(), facets: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>);

vi.mock('@/lib/api/endpoints/experiments', () => ({
  experimentsAPI: { list: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
}));

import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { runsAPI } from '@/lib/api/endpoints/runs';
import type { RunSummary } from '@/lib/validation/runs.schema';
import { AddRunsSheet } from '../components/add-runs-sheet';
import type { CohortRun } from '../components/cohort-strip';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const CAP = 3;

const SCALE_UP = 'experiment-scale-up';
const DOE = 'experiment-doe';

function run(index: number, experimentId: string | null = SCALE_UP): RunSummary {
  return {
    id: `run-${index}`,
    name: `run_100${index}`,
    status: 'completed',
    created_at: '2026-08-18T00:00:00Z',
    run_start_ts_utc: '2026-08-18T00:00:00Z',
    duration_hours: 48,
    program: 'FP-MAB-411',
    site: 'Singapore MSAT',
    experiment_id: experimentId,
  } as RunSummary;
}

const LIBRARY = [run(1), run(2), run(3, DOE), run(4, DOE)];

function cohortOf(count: number): CohortRun[] {
  return LIBRARY.slice(0, count).map((entry, index) => ({
    id: String(entry.id),
    name: entry.name,
    slot: index,
    failed: false,
  }));
}

function renderSheet(cohort: CohortRun[], onApply = vi.fn()) {
  const client = createTestQueryClient();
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
  vi.mocked(experimentsAPI.list).mockResolvedValue({
    experiments: [
      { id: SCALE_UP, name: 'Scale-up SCL01', run_count: 2 },
      { id: DOE, name: 'Feed DOE 08', run_count: 2 },
    ],
    total: 2,
    limit: 200,
    offset: 0,
  } as never);
});

async function rows() {
  return await screen.findAllByTestId('run-result-row');
}

function checkboxFor(name: string) {
  return screen.getByRole('checkbox', { name });
}

describe('the cohort cap', () => {
  it('says nothing about a cap below it', async () => {
    renderSheet(cohortOf(2));
    await rows();

    expect(screen.queryByTestId('cohort-cap-line')).not.toBeInTheDocument();
  });

  it('requires a named replacement at the cap and preserves the draft on cancellation', async () => {
    const user = userEvent.setup();
    const onApply = renderSheet(cohortOf(CAP));
    expect(await rows()).toHaveLength(LIBRARY.length);
    const line = screen.getByTestId('cohort-cap-line');
    expect(line).toHaveTextContent(`Limit reached (${CAP}). Ticking another run asks which one`);
    expect(line.className).not.toMatch(/warning|destructive/);
    expect(screen.getAllByRole('checkbox')).toHaveLength(LIBRARY.length);
    expect(screen.queryByRole('button', { name: 'Swap in' })).not.toBeInTheDocument();
    await user.click(checkboxFor('run_1004'));

    const picker = screen.getByTestId('swap-picker');
    expect(picker).toHaveTextContent('Which run should run_1004 replace?');
    expect(
      within(picker)
        .getAllByRole('button')
        .map((button) => button.textContent)
    ).toEqual(['run_1001', 'run_1002', 'run_1003', 'Cancel']);
    expect(onApply).not.toHaveBeenCalled();
    await user.click(within(picker).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByTestId('swap-picker')).not.toBeInTheDocument();
    expect(screen.getByTestId('apply-cohort')).toBeDisabled();
    expect(screen.getByTestId('cohort-cap-line')).toBeInTheDocument();

    await user.click(checkboxFor('run_1004'));
    await user.click(
      within(screen.getByTestId('swap-picker')).getByRole('button', { name: 'run_1002' })
    );
    await user.click(screen.getByTestId('apply-cohort'));
    expect(onApply).toHaveBeenCalledOnce();
    expect(onApply).toHaveBeenCalledWith(['run-1', 'run-4', 'run-3']);
  });

  it('unticks a run that is in the draft while the cap is reached', async () => {
    const user = userEvent.setup();
    renderSheet(cohortOf(CAP));
    await rows();

    await user.click(checkboxFor('run_1003'));

    expect(screen.queryByTestId('swap-picker')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cohort-cap-line')).not.toBeInTheDocument();
  });
});

describe('selecting a whole set of results', () => {
  it('adds the results up to the cap and says how many were left out', async () => {
    const user = userEvent.setup();
    const onApply = renderSheet(cohortOf(0));
    await rows();

    await user.click(screen.getByTestId('select-all-runs'));

    expect(screen.getByTestId('select-all-left-out')).toHaveTextContent('1 did not fit');
    expect(screen.getByTestId('cohort-cap-line')).toBeInTheDocument();

    await user.click(screen.getByTestId('apply-cohort'));
    expect(onApply).toHaveBeenCalledWith(['run-1', 'run-2', 'run-3']);
  });

  it('says nothing about runs left out when every result fits', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: LIBRARY.slice(0, 2),
      total: 2,
      limit: 50,
      offset: 0,
    } as never);
    renderSheet(cohortOf(0));
    await rows();

    await user.click(screen.getByTestId('select-all-runs'));

    expect(screen.queryByTestId('select-all-left-out')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cohort-cap-line')).not.toBeInTheDocument();
  });

  it('drops the left-out note once the search changes', async () => {
    const user = userEvent.setup();
    renderSheet(cohortOf(0));
    await rows();

    await user.click(screen.getByTestId('select-all-runs'));
    expect(screen.getByTestId('select-all-left-out')).toBeInTheDocument();

    fireEvent.change(screen.getByTestId('add-runs-search'), { target: { value: 'run' } });

    await waitFor(() =>
      expect(screen.queryByTestId('select-all-left-out')).not.toBeInTheDocument()
    );
  });

  it('offers no bulk select once the draft is full', async () => {
    renderSheet(cohortOf(CAP));
    await rows();

    expect(screen.queryByTestId('select-all-runs')).not.toBeInTheDocument();
  });
});

describe('the experiment filter', () => {
  it('groups the results under their experiment names', async () => {
    renderSheet(cohortOf(0));
    await rows();

    await waitFor(() =>
      expect(screen.getAllByTestId('experiment-group').map((group) => group.textContent)).toEqual([
        'Scale-up SCL012',
        'Feed DOE 082',
      ])
    );
  });

  it('asks the server for one experiment and names it on the filter', async () => {
    const user = userEvent.setup();
    renderSheet(cohortOf(0));
    await rows();

    await user.click(await screen.findByRole('combobox', { name: 'Experiment' }));
    await user.click(await screen.findByRole('option', { name: 'Feed DOE 08' }));

    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.at(-1)?.[0]).toMatchObject({
        experiment_id: DOE,
      })
    );
    expect(screen.getByRole('combobox', { name: 'Experiment' })).toHaveTextContent(
      'Experiment: Feed DOE 08'
    );
  });

  it('offers only experiments that have runs', async () => {
    const user = userEvent.setup();
    vi.mocked(experimentsAPI.list).mockResolvedValue({
      experiments: [
        { id: SCALE_UP, name: 'Scale-up SCL01', run_count: 2 },
        { id: DOE, name: 'Feed DOE 08', run_count: 0 },
      ],
      total: 2,
      limit: 200,
      offset: 0,
    } as never);
    renderSheet(cohortOf(0));
    await rows();

    await user.click(await screen.findByRole('combobox', { name: 'Experiment' }));

    expect(screen.queryByRole('option', { name: 'Feed DOE 08' })).not.toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Scale-up SCL01' })).toBeInTheDocument();
  });

  it('groups runs without an experiment last', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [run(1, null), run(2), run(3, null)],
      total: 3,
      limit: 50,
      offset: 0,
    } as never);
    renderSheet(cohortOf(0));
    await rows();

    await waitFor(() =>
      expect(screen.getAllByTestId('experiment-group').map((group) => group.textContent)).toEqual([
        'Scale-up SCL011',
        'No experiment2',
      ])
    );
  });
});

describe('the run library behind the sheet', () => {
  it('debounces the search rather than asking on every keystroke', async () => {
    const user = userEvent.setup();
    renderSheet(cohortOf(1));
    await rows();
    const before = vi.mocked(runsAPI.list).mock.calls.length;

    await user.type(screen.getByTestId('add-runs-search'), 'clean');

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

  it('names the status filter in words rather than its stored value', async () => {
    const user = userEvent.setup();
    renderSheet(cohortOf(0));
    await rows();

    await user.click(screen.getByRole('combobox', { name: 'Status' }));
    await user.click(await screen.findByRole('option', { name: 'Completed' }));

    expect(screen.getByRole('combobox', { name: 'Status' })).toHaveTextContent('Status: Completed');
  });
});
