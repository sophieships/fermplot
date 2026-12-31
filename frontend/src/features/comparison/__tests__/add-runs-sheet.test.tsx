import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { emptyRunFacets, runListItemFixture } from '@/__tests__/fixtures/run';
import { testQueryWrapper } from '@/__tests__/query-client';
import { renderApp } from '@/__tests__/test-app';
import type { RunListItem } from '@/lib/api/endpoints/runs';
import type { components } from '@/lib/api/generated/openapi';
import { AddRunsSheet } from '../components/add-runs-sheet';
import type { CohortRun } from '../components/cohort-strip';

const RUNS = '/api/runs';
const EXPERIMENTS = '/api/experiments';
const TREATMENTS = '/api/experiments/{experiment_id}/treatments';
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
  return { treatments, offset, total, limit: 1 };
}

const runPage = (runs: RunListItem[], total = runs.length, offset = 0) => ({
  runs,
  total,
  limit: 50,
  offset,
});

/** The filters of the last run list asked for. */
const lastQuery = () => Object.fromEntries(api.lastRequest('get', RUNS).query);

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
  render(
    <AddRunsSheet open={true} onOpenChange={vi.fn()} cohort={cohort} cap={CAP} onApply={onApply} />,
    { wrapper: testQueryWrapper() }
  );
  return onApply;
}

let api: ApiFetchStub;

beforeEach(() => {
  api = stubApiFetch();
  api.on('get', TREATMENTS, treatmentPage([]));
  api.on('get', RUNS, runPage(LIBRARY));
  api.on('get', '/api/runs/facets', {
    total: LIBRARY.length,
    facets: {
      ...emptyRunFacets,
      program: { buckets: [{ value: 'FP-MAB-411', count: 4 }], missing_count: 0 },
      site: { buckets: [{ value: 'Singapore MSAT', count: 4 }], missing_count: 0 },
    },
  });
  api.on('get', EXPERIMENTS, {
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
  vi.useRealTimers();
});

async function openSheet(cohortSize: number) {
  const onApply = renderSheet(cohortOf(cohortSize));
  await rows();
  return onApply;
}

async function rows() {
  return await screen.findAllByTestId('run-result-row');
}

function checkboxFor(name: string) {
  return screen.getByRole('checkbox', { name });
}

describe('factor values', () => {
  it('shows numeric values with units and categorical values for runs across treatment pages', async () => {
    api.on('get', TREATMENTS, ({ pathParams, query }) => {
      if (pathParams.experiment_id !== SCALE_UP) return treatmentPage([]);
      const offset = Number(query.get('offset'));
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
    api.on('get', RUNS, runPage([LIBRARY[0], ungrouped]));
    api.on(
      'get',
      TREATMENTS,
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
    await openSheet(2);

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
    await openSheet(CAP);

    await user.click(checkboxFor('run_1003'));

    expect(screen.queryByTestId('swap-picker')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cohort-cap-line')).not.toBeInTheDocument();
  });
});

describe('selecting a whole set of results', () => {
  it('adds the results up to the cap and says how many were left out', async () => {
    const user = userEvent.setup();
    const onApply = await openSheet(0);

    await user.click(screen.getByTestId('select-all-runs'));

    expect(screen.getByTestId('select-all-left-out')).toHaveTextContent('1 did not fit');
    expect(screen.getByTestId('cohort-cap-line')).toBeInTheDocument();

    await user.click(screen.getByTestId('apply-cohort'));
    expect(onApply).toHaveBeenCalledWith(['run-1', 'run-2', 'run-3']);
  });

  it('says nothing about runs left out when every result fits', async () => {
    const user = userEvent.setup();
    api.on('get', RUNS, runPage(LIBRARY.slice(0, 2)));
    await openSheet(0);

    await user.click(screen.getByTestId('select-all-runs'));

    expect(screen.queryByTestId('select-all-left-out')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cohort-cap-line')).not.toBeInTheDocument();
  });

  it('drops the left-out note once the search changes', async () => {
    const user = userEvent.setup();
    await openSheet(0);

    await user.click(screen.getByTestId('select-all-runs'));
    expect(screen.getByTestId('select-all-left-out')).toBeInTheDocument();

    fireEvent.change(screen.getByTestId('add-runs-search'), { target: { value: 'run' } });

    await waitFor(() =>
      expect(screen.queryByTestId('select-all-left-out')).not.toBeInTheDocument()
    );
  });

  it('offers no bulk select once the draft is full', async () => {
    await openSheet(CAP);

    expect(screen.queryByTestId('select-all-runs')).not.toBeInTheDocument();
  });
});

it('filters Compare by the selected seed run, even when a name is shared', async () => {
  const user = userEvent.setup();
  api.on('get', '/api/runs/facets', {
    total: 4,
    facets: {
      ...emptyRunFacets,
      seed_source: {
        buckets: [
          { value: 'seed-1', label: 'Flask · 12345678', count: 2 },
          { value: 'seed-2', label: 'Flask · 98765432', count: 2 },
        ],
        missing_count: 0,
      },
    },
  });
  await openSheet(0);
  await user.click(await screen.findByRole('combobox', { name: 'Seed source' }));
  await user.click(await screen.findByRole('option', { name: 'Flask · 98765432' }));
  await waitFor(() => expect(lastQuery()).toMatchObject({ seed_source: 'seed-2' }));
});

describe('the experiment filter', () => {
  it('groups the results under their experiment names', async () => {
    await openSheet(0);

    await waitFor(() =>
      expect(screen.getAllByTestId('experiment-group').map((group) => group.textContent)).toEqual([
        'Scale-up SCL01',
        'Feed DOE 08',
      ])
    );
  });

  it('asks the server for one experiment and names it on the filter', async () => {
    const user = userEvent.setup();
    await openSheet(0);

    await user.click(await screen.findByRole('combobox', { name: 'Experiment' }));
    await user.click(await screen.findByRole('option', { name: 'Feed DOE 08' }));

    await waitFor(() =>
      expect(lastQuery()).toMatchObject({
        experiment_id: DOE,
      })
    );
    expect(screen.getByRole('combobox', { name: 'Experiment' })).toHaveTextContent(
      'Experiment: Feed DOE 08'
    );
  });

  it('offers only experiments that have runs', async () => {
    const user = userEvent.setup();
    api.on('get', EXPERIMENTS, {
      experiments: [
        experimentFixture({ id: SCALE_UP, name: 'Scale-up SCL01', run_count: 2 }),
        experimentFixture({ id: DOE, name: 'Feed DOE 08', run_count: 0 }),
      ],
      total: 2,
      limit: 200,
      offset: 0,
    });
    await openSheet(0);

    await user.click(await screen.findByRole('combobox', { name: 'Experiment' }));

    expect(screen.queryByRole('option', { name: 'Feed DOE 08' })).not.toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Scale-up SCL01' })).toBeInTheDocument();
  });

  it('names a run experiment the experiments list did not return', async () => {
    api.on(
      'get',
      RUNS,
      runPage([{ ...run(1, 'experiment-2019'), experiment_name: 'Archive 2019' }, run(2)])
    );
    await openSheet(0);

    await waitFor(() =>
      expect(screen.getAllByTestId('experiment-group').map((group) => group.textContent)).toEqual([
        'Archive 2019',
        'Scale-up SCL01',
      ])
    );
  });

  it('groups runs without an experiment last', async () => {
    api.on('get', RUNS, runPage([run(1, null), run(2), run(3, null)]));
    await openSheet(0);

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
    api.on('get', RUNS, ({ query }) =>
      query.get('offset') === '50' ? runPage([RUN_51], 51, 50) : runPage(PAGE_ONE, 51, 0)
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
    expect(lastQuery()).toMatchObject({ limit: '50', offset: '50' });
    expect(await rows()).toHaveLength(1);
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument();
  });

  it('keeps a run ticked on the first page after Next and Previous', async () => {
    const user = userEvent.setup();
    const onApply = await openSheet(0);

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
    const onApply = await openSheet(0);

    await user.click(screen.getByRole('button', { name: 'Select page' }));

    expect(screen.getByTestId('select-all-left-out')).toHaveTextContent('47 did not fit');
    await user.click(screen.getByTestId('apply-cohort'));
    expect(onApply).toHaveBeenCalledWith(['run-1', 'run-2', 'run-3']);
  });

  it('starts a search on its first page even when Next is pressed before it settles', async () => {
    await openSheet(0);

    fireEvent.change(screen.getByTestId('add-runs-search'), { target: { value: 'run' } });
    fireEvent.click(screen.getByRole('button', { name: /Next/ }));

    await waitFor(() =>
      expect(lastQuery()).toMatchObject({
        search: 'run',
        offset: '0',
      })
    );
  });

  it('starts a changed filter on its first page', async () => {
    const user = userEvent.setup();
    await openSheet(0);
    await user.click(screen.getByRole('button', { name: /Next/ }));
    await screen.findByRole('checkbox', { name: 'run_51' });

    await user.click(await screen.findByRole('combobox', { name: 'Experiment' }));
    await user.click(await screen.findByRole('option', { name: 'Feed DOE 08' }));

    await waitFor(() =>
      expect(lastQuery()).toMatchObject({
        experiment_id: DOE,
        offset: '0',
      })
    );
  });
});

describe('the run library behind the sheet', () => {
  it('debounces the search rather than asking on every keystroke', async () => {
    await openSheet(1);
    vi.useFakeTimers();
    const before = api.requestsTo('get', RUNS).length;

    const search = screen.getByTestId('add-runs-search');
    for (const typed of ['c', 'cl', 'cle', 'clea', 'clean']) {
      fireEvent.change(search, { target: { value: typed } });
    }
    await act(async () => {
      await vi.advanceTimersByTimeAsync(299);
    });
    expect(api.requestsTo('get', RUNS)).toHaveLength(before);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(api.requestsTo('get', RUNS)).toHaveLength(before + 1);
    expect(lastQuery()).toMatchObject({ search: 'clean' });
  });

  it('says so when the library cannot be read, rather than showing an empty list', async () => {
    api.on('get', RUNS, refusal(503, 'Network error'));
    renderSheet(cohortOf(1));

    expect(await screen.findByRole('alert')).toHaveTextContent('Network error');
    const before = api.requestsTo('get', RUNS).length;
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(api.requestsTo('get', RUNS).length).toBeGreaterThan(before));
  });

  it('offers upload when there are no runs to choose', async () => {
    api.on('get', RUNS, runPage([]));
    await renderApp(
      <AddRunsSheet open onOpenChange={vi.fn()} cohort={[]} cap={CAP} onApply={vi.fn()} />,
      { auth: { role: 'technician' } }
    );
    expect(await screen.findByRole('link', { name: 'Upload a file' })).toHaveAttribute(
      'href',
      '/upload'
    );
  });

  it('names the status filter in words rather than its stored value', async () => {
    const user = userEvent.setup();
    await openSheet(0);

    await user.click(screen.getByRole('combobox', { name: 'Status' }));
    await user.click(await screen.findByRole('option', { name: 'Completed' }));

    expect(screen.getByRole('combobox', { name: 'Status' })).toHaveTextContent('Status: Completed');
  });

  it('lists two runs of one name as two rows and adds the one ticked', async () => {
    const twins = [1, 2].map((index) => ({ ...run(index), name: 'Tamminen2022_pH4_pair' }));
    api.on('get', RUNS, runPage(twins));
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
