import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { emptyRunFacets, runListItemFixture } from '@/__tests__/fixtures/run';
import { navigation } from '@/__tests__/navigation-mock';
import { preloadRunsTable } from '@/__tests__/runs-table-preload';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { runsAPI } from '@/lib/api/endpoints/runs';
import RunsView from '../runs-view';
import { renderWithProviders } from './test-utils';

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { list: vi.fn(), facets: vi.fn(), summary: vi.fn() },
      metricColumnParam: (code: string, aggregation: string) => `metric:${code}:${aggregation}`,
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);

vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({
      experimentsAPI: { list: vi.fn(), get: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>
);

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({
      metricsAPI: {
        list: vi.fn(async () => ({ metrics: [], total: 0, limit: 200, offset: 0 })),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>
);

vi.mock(
  '@/lib/api/endpoints/units',
  () =>
    ({
      unitsAPI: { list: vi.fn(async () => []) },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/units')>
);

vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    isSwitching: false,
    selectWorkspace: vi.fn(),
    recoverLostWorkspace: vi.fn(),
    principal: {
      active_workspace: { id: 'active-workspace', role: 'admin' },
      workspaces: [],
    },
  }),
}));

const EMPTY_SUMMARY_RESPONSE = {
  sparkline_metric: null,
  columns: [],
  runs: [],
};
const EXPERIMENT_ID = 'ffffffff-1111-4222-8333-444444444444';
const EXPERIMENT = {
  objective: null,
  experiment_type: 'unknown' as const,
  program: null,
  legacy_status: null,
  owner_membership_id: null,
  predecessor_id: null,
  record_revision: '0',
  context_revision: '0',
  planned_unit_count: 0,
  bound_unit_count: 0,
  started_at: null,
  completed_at: null,
  archived_at: null,
  archived_from_status: null,
  id: EXPERIMENT_ID,
  name: 'Glucose feed screen',
  description: 'Two-factor DOE',
  status: 'active' as const,
  editable: true,
  run_count: 4,
  created_at: '2026-08-01T00:00:00Z',
  updated_at: '2026-08-02T00:00:00Z',
};

const EMPTY_FACETS_RESPONSE = { facets: emptyRunFacets, total: 0 };

preloadRunsTable();

// Radix's Select drives its trigger with the pointer-capture APIs happy-dom does not
// implement, and the scale filter below is one.
beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

beforeEach(() => {
  vi.clearAllMocks();
  navigation.pathname = '/runs';
  vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
  vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  // One run, not none: an empty workspace is the onboarding state, which has no filter bar.
  vi.mocked(runsAPI.list).mockResolvedValue({
    runs: [
      runListItemFixture({
        id: 'run-1',
        name: 'Filterable Run',
        status: 'completed',
        created_at: '2026-01-01T00:00:00Z',
      }),
    ],
    total: 1,
    limit: 50,
    offset: 0,
  });
  vi.mocked(experimentsAPI.list).mockResolvedValue({
    experiments: [EXPERIMENT],
    total: 1,
    limit: 200,
    offset: 0,
  });
});

describe('RunsView with a sort in the URL', () => {
  it('forwards the sort field and order to the runs request', async () => {
    navigation.search = 'sort=start_time&order=asc';

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ sort: 'start_time', order: 'asc' }),
        expect.anything()
      )
    );
  });

  it('sends the list default when the URL names no order', async () => {
    navigation.search = '';

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(vi.mocked(runsAPI.list).mock.calls[0][0]).toMatchObject({
      sort: 'start_time',
      order: 'desc',
    });
    expect(navigation.push).not.toHaveBeenCalled();
    expect(navigation.replace).not.toHaveBeenCalledWith(expect.stringContaining('sort='));
  });

  it('drops a sort field the server would reject', async () => {
    navigation.search = 'sort=workspace_id&order=asc';

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(vi.mocked(runsAPI.list).mock.calls[0][0]).toMatchObject({
      sort: 'start_time',
      order: 'desc',
    });
  });

  it.each([
    ['Run', '', 'name', 'asc', 'Started'],
    ['Duration', 'sort=name&order=asc', 'duration_hours', 'asc', 'Run'],
    ['Duration', 'sort=duration_hours&order=asc', 'duration_hours', 'desc', ''],
    ['Duration', 'sort=duration_hours&order=desc', 'duration_hours', 'asc', ''],
    ['Started', 'sort=duration_hours&order=asc', 'start_time', 'asc', 'Duration'],
    ['Started', 'sort=start_time&order=asc', 'start_time', 'desc', ''],
  ] as const)(
    'clicking %s from "%s" sorts the server by %s %s alone and keeps the returned row order',
    async (label, query, field, order, previous) => {
      navigation.search = query;
      const user = userEvent.setup();
      vi.mocked(runsAPI.list).mockResolvedValue({
        runs: [
          runListItemFixture({
            id: 'first',
            name: 'Server Z',
            status: 'completed',
            created_at: '2026-01-01T00:00:00Z',
          }),
          runListItemFixture({
            id: 'second',
            name: 'Server A',
            status: 'completed',
            created_at: '2026-01-02T00:00:00Z',
          }),
        ],
        total: 2,
        limit: 50,
        offset: 0,
      });
      renderWithProviders(<RunsView />);
      await screen.findByRole('link', { name: 'Server Z' });

      await user.click(screen.getByRole('button', { name: label }));

      await waitFor(() =>
        expect(runsAPI.list).toHaveBeenLastCalledWith(
          expect.objectContaining({ sort: field, order }),
          expect.anything()
        )
      );
      expect(screen.getByRole('columnheader', { name: new RegExp(label) })).toHaveAttribute(
        'aria-sort',
        order === 'asc' ? 'ascending' : 'descending'
      );
      if (previous) {
        expect(screen.getByRole('columnheader', { name: new RegExp(previous) })).toHaveAttribute(
          'aria-sort',
          'none'
        );
      }
      expect(
        screen.getAllByRole('link', { name: /^Server/ }).map((link) => link.textContent)
      ).toEqual(['Server Z', 'Server A']);
    }
  );

  it('clears the URL when a click returns to the default sort', async () => {
    navigation.search = 'sort=start_time&order=asc';
    const user = userEvent.setup();
    renderWithProviders(<RunsView />);
    await screen.findByRole('link', { name: 'Filterable Run' });

    await user.click(screen.getByRole('button', { name: 'Started' }));

    await waitFor(() => expect(navigation.push).toHaveBeenLastCalledWith('/runs'));
  });

  it('never sends the order to the facets route', async () => {
    navigation.search = 'sort=name&order=desc';

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.facets).toHaveBeenCalled());
    const [facetParams] = vi.mocked(runsAPI.facets).mock.calls[0];
    expect(facetParams).not.toHaveProperty('sort');
    expect(facetParams).not.toHaveProperty('order');
  });
});

describe('RunsView with palette filter params in the URL', () => {
  it('forwards organism, product, and campaign to the runs request', async () => {
    navigation.search = 'organism=E.+coli&product=mAb-1&campaign=C-7';

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({
          organism: 'E. coli',
          product: 'mAb-1',
          campaign: 'C-7',
        }),
        expect.anything()
      )
    );
  });
});

describe('RunsView with a page in the URL', () => {
  const PAGE_RUN = runListItemFixture({
    id: 'page-run',
    name: 'Page Run',
    status: 'completed',
    created_at: '2026-01-01T00:00:00Z',
  });

  it('opens on the page the URL names', async () => {
    navigation.search = 'page=3';

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ limit: 50, offset: 100 }),
        expect.anything()
      )
    );
  });

  function listOnePageOf(total: number) {
    vi.mocked(runsAPI.list).mockImplementation(async (params) => ({
      runs: [PAGE_RUN],
      total,
      limit: 50,
      offset: params?.offset ?? 0,
    }));
  }

  it('pushes the page it moves to onto the URL', async () => {
    navigation.search = '';
    listOnePageOf(120);

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: /next/i }));

    expect(navigation.push).toHaveBeenLastCalledWith('/runs?page=2');
    expect(navigation.replace).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 50 }),
        expect.anything()
      )
    );
  });

  it('keeps the filters in the URL when it pages', async () => {
    navigation.search = 'program=Upstream';
    listOnePageOf(120);

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: /next/i }));

    expect(navigation.push).toHaveBeenLastCalledWith('/runs?program=Upstream&page=2');
  });

  it('replaces, without a history entry, when it corrects a page past the end', async () => {
    navigation.search = 'page=99';
    listOnePageOf(120);

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(navigation.replace).toHaveBeenLastCalledWith('/runs?page=3'));
    expect(navigation.push).not.toHaveBeenCalled();
  });
});

describe('RunsView scale filter', () => {
  it('forwards a URL scale as equal min and max bounds', async () => {
    navigation.search = 'scale_l=250';

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ scale_l_min: 250, scale_l_max: 250 }),
        expect.anything()
      )
    );
  });

  it('offers the populated scale buckets in the filter builder', async () => {
    navigation.search = '';
    vi.mocked(runsAPI.facets).mockResolvedValue({
      ...EMPTY_FACETS_RESPONSE,
      facets: {
        ...EMPTY_FACETS_RESPONSE.facets,
        scale_l: {
          buckets: [
            { value: 2, count: 4 },
            { value: 15, count: 6 },
            { value: 250, count: 3 },
            { value: 2000, count: 2 },
          ],
          missing_count: 0,
        },
      },
    });

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Scale/ }));

    expect(await screen.findByRole('option', { name: /250 L/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('option', { name: /2000 L/ }));

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ scale_l_min: 2000, scale_l_max: 2000 }),
        expect.anything()
      )
    );
    expect(screen.getByTestId('filter-chip-scale')).toHaveTextContent('2000 L');
  });

  it('drops a non-numeric scale instead of turning the list into an error', async () => {
    navigation.search = 'scale_l=big';

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(runsAPI.list).toHaveBeenLastCalledWith(
      expect.not.objectContaining({ scale_l_min: expect.anything() }),
      expect.anything()
    );
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
  });
});

describe('RunsView with an experiment_id in the URL', () => {
  it('forwards experiment_id to the runs request', async () => {
    navigation.search = `experiment_id=${EXPERIMENT_ID}`;

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ experiment_id: EXPERIMENT_ID }),
        expect.anything()
      )
    );
  });

  it('shows a removable chip naming the filtered experiment', async () => {
    navigation.search = `experiment_id=${EXPERIMENT_ID}`;

    renderWithProviders(<RunsView />);

    expect(await screen.findByTestId('filter-chip-experiment')).toHaveTextContent(
      'ExperimentisGlucose feed screen'
    );

    await userEvent.click(
      screen.getByRole('button', {
        name: 'Remove filter: experiment is Glucose feed screen',
      })
    );

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/runs'));
    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.not.objectContaining({ experiment_id: EXPERIMENT_ID }),
        expect.anything()
      )
    );
  });

  it('falls back to a prefix of the id when the name is not in the page it read', async () => {
    navigation.search = `experiment_id=${EXPERIMENT_ID}`;
    vi.mocked(experimentsAPI.list).mockResolvedValue({
      experiments: [],
      total: 0,
      limit: 200,
      offset: 0,
    });

    renderWithProviders(<RunsView />);

    expect(await screen.findByTestId('filter-chip-experiment')).toHaveTextContent('ffffffff');
  });

  it('drops a malformed experiment_id instead of turning the list into an error', async () => {
    navigation.search = 'experiment_id=not-a-uuid';

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(runsAPI.list).toHaveBeenLastCalledWith(
      expect.not.objectContaining({ experiment_id: expect.anything() }),
      expect.anything()
    );
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
    expect(experimentsAPI.list).not.toHaveBeenCalled();
  });

  it('keeps the chip and the list when the names read fails', async () => {
    navigation.search = `experiment_id=${EXPERIMENT_ID}`;
    vi.mocked(experimentsAPI.list).mockRejectedValue(new Error('names unavailable'));

    renderWithProviders(<RunsView />);

    expect(await screen.findByTestId('filter-chip-experiment')).toHaveTextContent('ffffffff');
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
  });

  it('drops the experiment filter with Clear all', async () => {
    navigation.search = `experiment_id=${EXPERIMENT_ID}&status=completed`;

    renderWithProviders(<RunsView />);
    await screen.findByTestId('filter-chip-experiment');

    await userEvent.click(screen.getByRole('button', { name: /Clear all/ }));

    await waitFor(() => expect(screen.queryByTestId('filter-chip-experiment')).toBeNull());
    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.not.objectContaining({ experiment_id: expect.anything() }),
        expect.anything()
      )
    );
  });

  it('reads no experiment names for an unfiltered list', async () => {
    navigation.search = '';

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(experimentsAPI.list).not.toHaveBeenCalled();
  });
});

describe('RunsView filter chips and the URL', () => {
  it('turns three URL filters into three chips', async () => {
    navigation.search =
      'status=completed&status=archived&site=Basel+pilot&started_after=2024-07-01';

    renderWithProviders(<RunsView />);

    const chips = await screen.findByTestId('runs-filter-chips');
    expect(chips.querySelectorAll('[data-testid^="filter-chip-"]')).toHaveLength(3);
    expect(screen.getByTestId('filter-chip-status')).toHaveTextContent('Completed, Archived');
    expect(screen.getByTestId('filter-chip-site')).toHaveTextContent('Basel pilot');
    expect(screen.getByTestId('filter-chip-started-after')).toHaveTextContent('2024-07-01');
  });

  it('forwards repeated statuses and the started window to the request', async () => {
    navigation.search =
      'status=completed&status=archived&started_after=2024-07-01&started_before=2025-07-01';

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({
          status: ['completed', 'archived'],
          started_after: '2024-07-01',
          started_before: '2025-07-01',
        }),
        expect.anything()
      )
    );
  });

  it('keeps a status the run machine does not declare applied, matching no run', async () => {
    navigation.search = 'status=failed';

    renderWithProviders(<RunsView />);

    expect(await screen.findByTestId('runs-no-matches')).toBeInTheDocument();
    expect(screen.getByTestId('filter-chip-status')).toHaveTextContent('failed');
    expect(screen.queryByText('Filterable Run')).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Remove filter: status is failed' }));

    expect(await screen.findByText('Filterable Run')).toBeInTheDocument();
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/runs'));
  });

  it('sends only the declared statuses when the URL mixes in an undeclared one', async () => {
    navigation.search = 'status=aborted&status=running';

    renderWithProviders(<RunsView />);

    expect(await screen.findByTestId('filter-chip-status')).toHaveTextContent('Running, aborted');
    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ status: ['running'] }),
        expect.anything()
      )
    );
  });

  it('drops a malformed started bound instead of turning the list into an error', async () => {
    navigation.search = 'started_after=last-tuesday';

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(runsAPI.list).toHaveBeenLastCalledWith(
      expect.not.objectContaining({ started_after: expect.anything() }),
      expect.anything()
    );
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
  });

  it('writes a chip removal back to the URL', async () => {
    navigation.search = 'status=completed&site=Basel+pilot';

    renderWithProviders(<RunsView />);

    await userEvent.click(
      await screen.findByRole('button', {
        name: 'Remove filter: status is Completed',
      })
    );

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/runs?site=Basel+pilot'));
  });

  it('adds a status filter from the builder and puts it in the URL', async () => {
    navigation.search = '';

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Status/ }));
    await userEvent.click(await screen.findByRole('option', { name: 'Status is…' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Archived' }));

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/runs?status=archived'));
    expect(screen.getByTestId('filter-chip-status')).toHaveTextContent('Archived');
  });

  it('picks an experiment by name and puts its id in the URL', async () => {
    navigation.search = '';

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Experiment/ }));

    expect(screen.queryByLabelText('Experiment id')).toBeNull();
    await userEvent.click(await screen.findByRole('option', { name: /Glucose feed screen/ }));

    await waitFor(() =>
      expect(navigation.replace).toHaveBeenCalledWith(`/runs?experiment_id=${EXPERIMENT_ID}`)
    );
    expect(await screen.findByTestId('filter-chip-experiment')).toHaveTextContent(
      'Glucose feed screen'
    );
  });

  it('still finds an experiment by a pasted id', async () => {
    navigation.search = '';

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Experiment/ }));
    await userEvent.click(await screen.findByRole('combobox', { name: 'Choose an experiment' }));
    await userEvent.paste(EXPERIMENT_ID);

    expect(await screen.findByRole('option', { name: /Glucose feed screen/ })).toBeInTheDocument();
  });

  it('says the experiments are still being read rather than that there are none', async () => {
    navigation.search = '';
    vi.mocked(experimentsAPI.list).mockReturnValue(new Promise(() => {}));

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Experiment/ }));

    expect(await screen.findByText('Reading experiments…')).toBeInTheDocument();
    expect(screen.queryByText('No experiments in this workspace.')).toBeNull();
  });
});

describe('RunsView in a workspace with more experiments than one names page', () => {
  const olderChipNamed = () =>
    waitFor(() =>
      expect(screen.getByTestId('filter-chip-experiment')).toHaveTextContent('Older seed train')
    );

  const OLDER_ID = 'eeeeeeee-1111-4222-8333-444444444444';

  beforeEach(() => {
    vi.mocked(experimentsAPI.list).mockResolvedValue({
      experiments: Array.from({ length: 200 }, (_, index) => ({
        ...EXPERIMENT,
        id: `00000000-0000-4000-8000-${String(index).padStart(12, '0')}`,
        name: `Recent study ${index}`,
      })),
      total: 201,
      limit: 200,
      offset: 0,
    });
    vi.mocked(experimentsAPI.get).mockResolvedValue(
      experimentFixture({ ...EXPERIMENT, id: OLDER_ID, name: 'Older seed train' })
    );
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [
        runListItemFixture({
          id: 'run-1',
          name: 'Filterable Run',
          status: 'completed',
          created_at: '2026-01-01T00:00:00Z',
          experiment_id: OLDER_ID,
        }),
      ],
      total: 1,
      limit: 50,
      offset: 0,
    });
  });

  it('names the filter chip for an experiment past the first page', async () => {
    navigation.search = `experiment_id=${OLDER_ID}`;

    renderWithProviders(<RunsView />);

    await olderChipNamed();
    expect(experimentsAPI.get).toHaveBeenCalledTimes(1);
  });

  it('names the group of an experiment past the first page', async () => {
    navigation.search = '';

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'No grouping' }));
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Grouped by experiment' }));

    expect(
      await screen.findByRole('button', { name: 'Older seed train 1 run here' })
    ).toBeInTheDocument();
  });

  it('names the filter chip after one failed read of that experiment', async () => {
    navigation.search = `experiment_id=${OLDER_ID}`;
    vi.mocked(experimentsAPI.get).mockRejectedValueOnce(new Error('rate limited'));

    renderWithProviders(<RunsView />);

    await olderChipNamed();
    expect(experimentsAPI.get).toHaveBeenCalledTimes(2);
  });

  it('keeps the id prefix when that experiment cannot be read', async () => {
    navigation.search = `experiment_id=${OLDER_ID}`;
    vi.mocked(experimentsAPI.get).mockRejectedValue(new Error('not found'));

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(experimentsAPI.get).toHaveBeenCalled());
    expect(await screen.findByTestId('filter-chip-experiment')).toHaveTextContent('eeeeeeee');
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
  });
});

describe('RunsView metric columns and the URL', () => {
  it('asks the summary route for the columns the URL names', async () => {
    navigation.search = 'column=titer:last&column=vcd:max';

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.summary).toHaveBeenCalledWith(
        expect.objectContaining({
          ids: ['run-1'],
          columns: ['metric:titer:last', 'metric:vcd:max'],
        }),
        expect.anything()
      )
    );
  });

  it('drops a malformed column instead of turning the list into an error', async () => {
    navigation.search = 'column=titer:median&column=vcd:max';

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.summary).toHaveBeenCalled());
    expect(runsAPI.summary).toHaveBeenLastCalledWith(
      expect.objectContaining({ columns: ['metric:vcd:max'] }),
      expect.anything()
    );
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
  });

  it('asks for every run on the page in a single call', async () => {
    navigation.search = '';
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: Array.from({ length: 12 }, (_, index) =>
        runListItemFixture({
          id: `run-${index}`,
          name: `Run ${index}`,
          status: 'completed',
          created_at: '2026-01-01T00:00:00Z',
        })
      ),
      total: 12,
      limit: 50,
      offset: 0,
    });

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.summary).toHaveBeenCalled());
    expect(vi.mocked(runsAPI.summary).mock.calls).toHaveLength(1);
    expect(vi.mocked(runsAPI.summary).mock.calls[0][0].ids).toHaveLength(12);
  });
});

describe('RunsView metric columns across an external navigation', () => {
  it('keeps the stored columns when a URL that names none arrives', async () => {
    const store = new Map<string, string>([
      ['runs_metric_columns', JSON.stringify(['titer:last'])],
    ]);
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => store.set(key, value),
      removeItem: (key: string) => store.delete(key),
      clear: () => store.clear(),
    });
    navigation.search = '';

    const { rerender } = renderWithProviders(<RunsView />);
    await waitFor(() =>
      expect(runsAPI.summary).toHaveBeenCalledWith(
        expect.objectContaining({ columns: ['metric:titer:last'] }),
        expect.anything()
      )
    );

    navigation.search = 'program=Upstream';
    rerender(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ program: 'Upstream' }),
        expect.anything()
      )
    );
    expect(vi.mocked(runsAPI.summary).mock.calls.at(-1)?.[0].columns).toEqual([
      'metric:titer:last',
    ]);
    vi.unstubAllGlobals();
  });
});

describe('RunsView taking a metric column away', () => {
  const TITER = metricFixture('titer', 'Titer', { measurement_category: 'offline_assay' });

  function stubStorage(initial: [string, string][] = []) {
    const store = new Map<string, string>(initial);
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => store.set(key, value),
      removeItem: (key: string) => store.delete(key),
      clear: () => store.clear(),
    });
    return store;
  }

  function lastUrl(): string {
    const calls = [...navigation.replace.mock.calls, ...navigation.push.mock.calls];
    return String(calls.at(-1)?.[0] ?? '');
  }

  beforeEach(() => {
    vi.mocked(metricsAPI.list).mockResolvedValue({
      metrics: [TITER],
      total: 1,
    });
  });

  it('puts a metric with an unfamiliar category under Other in Add column', async () => {
    vi.mocked(metricsAPI.list).mockResolvedValue({
      metrics: [{ ...TITER, measurement_category: 'sensor' as typeof TITER.measurement_category }],
      total: 1,
    });
    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Add column' }));

    const group = await screen.findByText('Other', { exact: true });
    expect(within(group.parentElement!).getByRole('option', { name: /^Titer/ })).toBeVisible();
  });

  it('unticks a column in the picker and drops it from the URL', async () => {
    stubStorage([['runs_metric_columns', JSON.stringify(['titer:last'])]]);
    navigation.search = 'column=titer:last';

    renderWithProviders(<RunsView />);
    await waitFor(() => expect(runsAPI.summary).toHaveBeenCalled());

    await userEvent.click(await screen.findByRole('button', { name: 'Add column' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Titer/ }));

    const row = await screen.findByRole('option', { name: /Titer · last/ });
    expect(row).toHaveAttribute('aria-selected', 'true');

    await userEvent.click(row);

    await waitFor(() => expect(lastUrl()).not.toContain('column=titer'));
    vi.unstubAllGlobals();
  });

  it('searches the server for a column metric that is on no first page', async () => {
    vi.mocked(metricsAPI.list).mockImplementation(async (params) =>
      params?.search === 'tit' ? { metrics: [TITER], total: 1 } : { metrics: [], total: 201 }
    );

    renderWithProviders(<RunsView />);
    await waitFor(() => expect(runsAPI.summary).toHaveBeenCalled());

    await userEvent.click(await screen.findByRole('button', { name: 'Add column' }));
    await userEvent.type(screen.getByRole('combobox', { name: 'Search metrics' }), 'tit');
    await userEvent.click(await screen.findByRole('option', { name: /^Titer/ }));
    await userEvent.click(await screen.findByRole('option', { name: /Titer · last/ }));

    await waitFor(() => expect(lastUrl()).toContain('column=titer%3Alast'));
  });

  it('removes a column from its header in one click', async () => {
    stubStorage([['runs_metric_columns', JSON.stringify(['titer:last'])]]);
    navigation.search = 'column=titer:last';

    renderWithProviders(<RunsView />);
    await waitFor(() => expect(runsAPI.summary).toHaveBeenCalled());

    await userEvent.click(await screen.findByRole('button', { name: /^Remove the Titer/ }));

    await waitFor(() => expect(lastUrl()).not.toContain('column=titer'));
    vi.unstubAllGlobals();
  });

  it('clears the stored set when the last column goes', async () => {
    const store = stubStorage([['runs_metric_columns', JSON.stringify(['titer:last'])]]);
    navigation.search = 'column=titer:last';

    renderWithProviders(<RunsView />);
    await waitFor(() => expect(runsAPI.summary).toHaveBeenCalled());

    await userEvent.click(await screen.findByRole('button', { name: /^Remove the Titer/ }));

    await waitFor(() => expect(store.has('runs_metric_columns')).toBe(false));
    vi.unstubAllGlobals();
  });
});

describe('RunsView with flagged in the URL', () => {
  it('asks the list and facets for flagged runs and shows a removable chip', async () => {
    navigation.search = 'flagged=true';

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ flagged: true }),
        expect.anything()
      )
    );
    expect(runsAPI.facets).toHaveBeenCalledWith(
      expect.objectContaining({ flagged: true }),
      expect.anything()
    );
    expect(await screen.findByTestId('filter-chip-flagged')).toHaveTextContent(
      'Qualityhasflagged points'
    );

    await userEvent.click(
      screen.getByRole('button', { name: 'Remove filter: quality has flagged points' })
    );

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/runs'));
    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.not.objectContaining({ flagged: expect.anything() }),
        expect.anything()
      )
    );
  });

  it('adds the flagged filter from the filter builder', async () => {
    navigation.search = '';

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Flagged points/ }));

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ flagged: true }),
        expect.anything()
      )
    );
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/runs?flagged=true'));
  });
});
