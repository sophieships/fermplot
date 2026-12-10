import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { emptyRunFacets, runListItemFixture } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { createTestQueryClient } from '@/__tests__/query-client';

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { list: vi.fn(), facets: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);

vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({
      experimentsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>
);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
}));

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { type RunListItem, runsAPI } from '@/lib/api/endpoints/runs';
import type { components } from '@/lib/api/generated/openapi';
import { AddRunsSheet } from '../components/add-runs-sheet';
import type { CohortRun } from '../components/cohort-strip';

const CAP = 3;

const SCALE_UP = 'experiment-scale-up';
const DOE = 'experiment-doe';
const EXPERIMENT_NAMES: Record<string, string> = {
  [SCALE_UP]: 'Scale-up SCL01',
  [DOE]: 'Feed DOE 08',
};

function run(index: number, experimentId: string | null = SCALE_UP): RunListItem {
  return runListItemFixture({
    id: `run-${index}`,
    name: `run_100${index}`,
    status: 'completed',
    created_at: '2026-08-18T00:00:00Z',
    run_start_ts_utc: '2026-08-18T00:00:00Z',
    duration_hours: 48,
    program: 'FP-MAB-411',
    site: 'Singapore MSAT',
    experiment_id: experimentId,
    experiment_name: experimentId ? EXPERIMENT_NAMES[experimentId] : null,
  });
}

const LIBRARY = [run(1), run(2), run(3, DOE), run(4, DOE)];
const fetchTreatments = vi.fn<typeof fetch>();
const methanol: components['schemas']['TreatmentFactorValue'] = {
  factor_id: 'methanol-factor',
  factor_version_id: 'methanol-version',
  factor_name: 'Methanol setpoint',
  value_numeric: '1.5',
  value_categorical: null,
  unit_id: 'grams-per-litre',
  unit_symbol: 'g/L',
  dimensionless: false,
};

function treatmentPage(
  treatments: components['schemas']['TreatmentRead'][],
  offset = 0,
  total = treatments.length
) {
  return jsonResponse({ treatments, offset, total, limit: 1 });
}

function cohortOf(count: number): CohortRun[] {
  return LIBRARY.slice(0, count).map((entry, index) => ({
    id: String(entry.id),
    name: entry.name,
    slot: index,
    dash: 0,
    condition: null,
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
  vi.stubGlobal('fetch', fetchTreatments);
  fetchTreatments.mockImplementation(async () => treatmentPage([]));
  vi.mocked(runsAPI.list).mockResolvedValue({
    runs: LIBRARY,
    total: LIBRARY.length,
    limit: 50,
    offset: 0,
  });
  vi.mocked(runsAPI.facets).mockResolvedValue({
    total: LIBRARY.length,
    facets: {
      ...emptyRunFacets,
      program: { buckets: [{ value: 'FP-MAB-411', count: 4 }], missing_count: 0 },
      site: { buckets: [{ value: 'Singapore MSAT', count: 4 }], missing_count: 0 },
    },
  });
  vi.mocked(experimentsAPI.list).mockResolvedValue({
    experiments: [
      experimentFixture({ id: SCALE_UP, name: 'Scale-up SCL01', run_count: 2 }),
      experimentFixture({ id: DOE, name: 'Feed DOE 08', run_count: 2 }),
    ],
    total: 2,
    limit: 200,
    offset: 0,
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

async function rows() {
  return await screen.findAllByTestId('run-result-row');
}

function checkboxFor(name: string) {
  return screen.getByRole('checkbox', { name });
}

describe('factor values', () => {
  it('shows numeric values with units and categorical values for runs across treatment pages', async () => {
    fetchTreatments.mockImplementation(async (input) => {
      const url = new URL(String(input));
      if (!url.pathname.endsWith(`/${SCALE_UP}/treatments`)) return treatmentPage([]);
      const offset = Number(url.searchParams.get('offset'));
      return treatmentPage(
        [
          {
            id: `treatment-${offset}`,
            kind: 'planned',
            label: 'Treatment',
            run_ids: [LIBRARY[offset].id],
            factor_values: [
              { ...methanol, value_numeric: offset === 0 ? '0.5' : '1.5' },
              {
                factor_id: 'strain-factor',
                factor_version_id: 'strain-version',
                factor_name: 'Strain',
                value_numeric: null,
                value_categorical: 'A',
                unit_id: null,
                unit_symbol: null,
                dimensionless: true,
              },
            ],
          },
        ],
        offset,
        2
      );
    });
    renderSheet([]);

    const [first, second, otherExperiment] = await rows();
    expect(await within(first).findByText('Methanol setpoint 0.5 g/L · Strain A')).toBeVisible();
    expect(await within(second).findByText('Methanol setpoint 1.5 g/L · Strain A')).toBeVisible();
    expect(within(otherExperiment).queryByText(/Methanol setpoint/)).not.toBeInTheDocument();
  });

  it('shows no factor values for a run outside an experiment', async () => {
    const ungrouped = run(2, null);
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [LIBRARY[0], ungrouped],
      total: 2,
      limit: 50,
      offset: 0,
    });
    fetchTreatments.mockImplementation(async () =>
      treatmentPage([
        {
          id: 'treatment-0',
          kind: 'planned',
          label: 'Treatment',
          run_ids: [LIBRARY[0].id],
          factor_values: [methanol],
        },
      ])
    );
    renderSheet([]);

    const [bound, outside] = await rows();
    expect(await within(bound).findByText('Methanol setpoint 1.5 g/L')).toBeVisible();
    expect(within(outside).getByRole('checkbox', { name: ungrouped.name })).toBeVisible();
    expect(within(outside).queryByText(/Methanol setpoint/)).not.toBeInTheDocument();
  });
});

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
    });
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
        'Scale-up SCL01',
        'Feed DOE 08',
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
        experimentFixture({ id: SCALE_UP, name: 'Scale-up SCL01', run_count: 2 }),
        experimentFixture({ id: DOE, name: 'Feed DOE 08', run_count: 0 }),
      ],
      total: 2,
      limit: 200,
      offset: 0,
    });
    renderSheet(cohortOf(0));
    await rows();

    await user.click(await screen.findByRole('combobox', { name: 'Experiment' }));

    expect(screen.queryByRole('option', { name: 'Feed DOE 08' })).not.toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Scale-up SCL01' })).toBeInTheDocument();
  });

  it('names a run experiment the experiments list did not return', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [{ ...run(1, 'experiment-2019'), experiment_name: 'Archive 2019' }, run(2)],
      total: 2,
      limit: 50,
      offset: 0,
    });
    renderSheet(cohortOf(0));
    await rows();

    await waitFor(() =>
      expect(screen.getAllByTestId('experiment-group').map((group) => group.textContent)).toEqual([
        'Archive 2019',
        'Scale-up SCL01',
      ])
    );
  });

  it('groups runs without an experiment last', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [run(1, null), run(2), run(3, null)],
      total: 3,
      limit: 50,
      offset: 0,
    });
    renderSheet(cohortOf(0));
    await rows();

    await waitFor(() =>
      expect(screen.getAllByTestId('experiment-group').map((group) => group.textContent)).toEqual([
        'Scale-up SCL01',
        'No experiment',
      ])
    );
  });
});

describe('paging through the results', () => {
  const PAGE_ONE = Array.from({ length: 50 }, (_, index) => run(index + 1));
  const RUN_51 = { ...run(51), name: 'run_51' };

  beforeEach(() => {
    vi.mocked(runsAPI.list).mockImplementation(async (params) =>
      (params?.offset ?? 0) === 50
        ? { runs: [RUN_51], total: 51, limit: 50, offset: 50 }
        : { runs: PAGE_ONE, total: 51, limit: 50, offset: 0 }
    );
  });

  it('reaches the run past the first page', async () => {
    const user = userEvent.setup();
    renderSheet(cohortOf(0));
    expect(await rows()).toHaveLength(50);

    await user.click(screen.getByRole('button', { name: /Next/ }));

    await waitFor(() =>
      expect(screen.getByRole('checkbox', { name: 'run_51' })).toBeInTheDocument()
    );
    expect(vi.mocked(runsAPI.list).mock.calls.at(-1)?.[0]).toMatchObject({ limit: 50, offset: 50 });
    expect(await rows()).toHaveLength(1);
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument();
  });

  it('keeps a run ticked on the first page after Next and Previous', async () => {
    const user = userEvent.setup();
    const onApply = renderSheet(cohortOf(0));
    await rows();

    await user.click(checkboxFor('run_1001'));
    await user.click(screen.getByRole('button', { name: /Next/ }));
    await user.click(await screen.findByRole('checkbox', { name: 'run_51' }));
    await user.click(screen.getByRole('button', { name: /Previous/ }));

    await waitFor(() => expect(checkboxFor('run_1001')).toBeChecked());
    await user.click(screen.getByTestId('apply-cohort'));
    expect(onApply).toHaveBeenCalledWith(['run-1', 'run-51']);
  });

  it('selects only the runs on the page it shows', async () => {
    const user = userEvent.setup();
    const onApply = renderSheet(cohortOf(0));
    await rows();

    await user.click(screen.getByRole('button', { name: 'Select page' }));

    expect(screen.getByTestId('select-all-left-out')).toHaveTextContent('47 did not fit');
    await user.click(screen.getByTestId('apply-cohort'));
    expect(onApply).toHaveBeenCalledWith(['run-1', 'run-2', 'run-3']);
  });

  it('starts a search on its first page even when Next is pressed before it settles', async () => {
    renderSheet(cohortOf(0));
    await rows();

    fireEvent.change(screen.getByTestId('add-runs-search'), { target: { value: 'run' } });
    fireEvent.click(screen.getByRole('button', { name: /Next/ }));

    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.at(-1)?.[0]).toMatchObject({
        search: 'run',
        offset: 0,
      })
    );
  });

  it('starts a changed filter on its first page', async () => {
    const user = userEvent.setup();
    renderSheet(cohortOf(0));
    await rows();
    await user.click(screen.getByRole('button', { name: /Next/ }));
    await screen.findByRole('checkbox', { name: 'run_51' });

    await user.click(await screen.findByRole('combobox', { name: 'Experiment' }));
    await user.click(await screen.findByRole('option', { name: 'Feed DOE 08' }));

    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.at(-1)?.[0]).toMatchObject({
        experiment_id: DOE,
        offset: 0,
      })
    );
  });
});

describe('the run library behind the sheet', () => {
  it('debounces the search rather than asking on every keystroke', async () => {
    renderSheet(cohortOf(1));
    await rows();
    vi.useFakeTimers();
    const before = vi.mocked(runsAPI.list).mock.calls.length;

    const search = screen.getByTestId('add-runs-search');
    for (const typed of ['c', 'cl', 'cle', 'clea', 'clean']) {
      fireEvent.change(search, { target: { value: typed } });
    }
    await act(async () => {
      await vi.advanceTimersByTimeAsync(299);
    });
    expect(runsAPI.list).toHaveBeenCalledTimes(before);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(runsAPI.list).toHaveBeenCalledTimes(before + 1);
    expect(runsAPI.list).toHaveBeenLastCalledWith(
      expect.objectContaining({ search: 'clean' }),
      expect.anything()
    );
  });

  it('says so when the library cannot be read, rather than showing an empty list', async () => {
    vi.mocked(runsAPI.list).mockRejectedValue(new Error('Network error'));
    renderSheet(cohortOf(1));

    expect(await screen.findByRole('alert')).toHaveTextContent('Network error');
    const before = vi.mocked(runsAPI.list).mock.calls.length;
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(vi.mocked(runsAPI.list).mock.calls.length).toBeGreaterThan(before));
  });

  it('says the search matched nothing, rather than drawing nothing', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [],
      total: 0,
      limit: 50,
      offset: 0,
    });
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

  it('lists two runs of one name as two rows and adds the one ticked', async () => {
    const twins = [1, 2].map((index) => ({ ...run(index), name: 'Tamminen2022_pH4_pair' }));
    vi.mocked(runsAPI.list).mockResolvedValue({ runs: twins, total: 2, limit: 50, offset: 0 });
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const user = userEvent.setup();
    const onApply = renderSheet(cohortOf(0));

    expect(await rows()).toHaveLength(2);
    await user.click(screen.getAllByRole('checkbox', { name: 'Tamminen2022_pH4_pair' })[1]);
    await user.click(screen.getByTestId('apply-cohort'));

    expect(onApply).toHaveBeenCalledWith(['run-2']);
    expect(errors.mock.calls.flat().join(' ')).not.toMatch(/same key/);
    errors.mockRestore();
  });
});
