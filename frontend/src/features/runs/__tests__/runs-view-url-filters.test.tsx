import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { runsAPI } from '@/lib/api/endpoints/runs';
import RunsView from '../runs-view';
import { renderWithProviders } from './test-utils';

const mocks = vi.hoisted(() => ({
  searchParams: new URLSearchParams(),
  replace: vi.fn(),
  push: vi.fn(),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { list: vi.fn(), facets: vi.fn(), summary: vi.fn() },
  metricColumnParam: (code: string, aggregation: string) => `metric:${code}:${aggregation}`,
}));

vi.mock('@/lib/api/endpoints/experiments', () => ({
  experimentsAPI: { list: vi.fn(), get: vi.fn() },
}));

vi.mock('@/lib/api/endpoints/metrics', () => ({
  metricsAPI: { list: vi.fn(async () => ({ metrics: [], total: 0, limit: 200, offset: 0 })) },
}));

vi.mock('@/lib/api/endpoints/units', () => ({
  unitsAPI: { list: vi.fn(async () => []) },
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
  usePathname: () => '/runs',
  useSearchParams: () => mocks.searchParams,
}));

// RunsView reads the workspace role to gate its bulk archive; these cases are about URL
// filters, so the role only needs to exist.
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    isSwitching: false,
    selectWorkspace: vi.fn(),
    principal: { active_workspace: { id: 'active-workspace', role: 'admin' }, workspaces: [] },
  }),
}));

const EMPTY_SUMMARY_RESPONSE = { sparkline_metric: null, columns: [], runs: [] };
const EMPTY_FACET_FIELD = { buckets: [], missing_count: 0 };
const EXPERIMENT_ID = 'ffffffff-1111-4222-8333-444444444444';
const EXPERIMENT = {
  id: EXPERIMENT_ID,
  name: 'Glucose feed screen',
  description: 'Two-factor DOE',
  status: 'active',
  run_count: 4,
  created_at: '2026-08-01T00:00:00Z',
  updated_at: '2026-08-02T00:00:00Z',
};

const EMPTY_FACETS_RESPONSE = {
  facets: {
    program: EMPTY_FACET_FIELD,
    site: EMPTY_FACET_FIELD,
    scale_l: EMPTY_FACET_FIELD,
    organism: EMPTY_FACET_FIELD,
    product: EMPTY_FACET_FIELD,
    model_key: EMPTY_FACET_FIELD,
    operation_mode: EMPTY_FACET_FIELD,
    anomaly_profile: EMPTY_FACET_FIELD,
    campaign: EMPTY_FACET_FIELD,
    seed: EMPTY_FACET_FIELD,
    tags: EMPTY_FACET_FIELD,
  },
  total: 0,
};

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
  vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
  vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  // One run, not none: an empty workspace is the onboarding state, which replaces the
  // filter bar these cases are about.
  vi.mocked(runsAPI.list).mockResolvedValue({
    runs: [
      {
        id: 'run-1',
        name: 'Filterable Run',
        status: 'completed',
        created_at: '2026-01-01T00:00:00Z',
      },
    ] as never,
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

// A sorted list is a link worth sending, and the order has to reach the server: the client
// only ever holds 50 of a thousand rows, so it cannot answer "the oldest run" itself (#560).
describe('RunsView with a sort in the URL', () => {
  it('forwards the sort field and order to the runs request', async () => {
    mocks.searchParams = new URLSearchParams('sort=start_time&order=asc');

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ sort: 'start_time', order: 'asc' }),
        expect.anything()
      )
    );
  });

  // The header paints Started descending as the list's default, so the request has to
  // carry it: the server's own default is `created_at`, and a header claiming an order
  // the rows are not in is the thing "sort state is visible, never inferred" forbids.
  it('sends the list default when the URL names no order', async () => {
    mocks.searchParams = new URLSearchParams();

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(vi.mocked(runsAPI.list).mock.calls[0][0]).toMatchObject({
      sort: 'start_time',
      order: 'desc',
    });
    // ...and the URL still says only what was chosen.
    expect(mocks.push).not.toHaveBeenCalled();
    expect(mocks.replace).not.toHaveBeenCalledWith(expect.stringContaining('sort='));
  });

  // The server 422s on a field outside its allowlist, and a 422 here replaces the whole
  // list with an error card — the trap `experiment_id` fell into (#470). It degrades to
  // the list's own default, which is always a field the server accepts.
  it('drops a sort field the server would reject', async () => {
    mocks.searchParams = new URLSearchParams('sort=workspace_id&order=asc');

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(vi.mocked(runsAPI.list).mock.calls[0][0]).toMatchObject({
      sort: 'start_time',
      order: 'desc',
    });
  });

  // The header is the only sort control there is, so it has to reach the request. Closes
  // the gap #560 named: 21 pages of runs and no way to ask for the oldest one.
  it('asks the server for a new order when a column header is clicked', async () => {
    const user = userEvent.setup();
    mocks.searchParams = new URLSearchParams();
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [
        {
          id: 'run-1',
          name: 'Sortable Run',
          status: 'completed',
          created_at: '2026-01-01T00:00:00Z',
        },
      ] as never,
      total: 1,
      limit: 50,
      offset: 0,
    });

    renderWithProviders(<RunsView />);

    const header = await screen.findByRole('button', { name: 'Started' });
    // The default order is visible before anything is clicked: Started, descending.
    expect(screen.getByRole('columnheader', { name: /Started/ })).toHaveAttribute(
      'aria-sort',
      'descending'
    );

    await user.click(header);

    expect(mocks.push).toHaveBeenCalledWith('/runs?sort=start_time&order=asc');
    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ sort: 'start_time', order: 'asc' }),
        expect.anything()
      )
    );
    expect(screen.getByRole('columnheader', { name: /Started/ })).toHaveAttribute(
      'aria-sort',
      'ascending'
    );
  });

  it('never sends the order to the facets route', async () => {
    mocks.searchParams = new URLSearchParams('sort=name&order=desc');

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.facets).toHaveBeenCalled());
    const [facetParams] = vi.mocked(runsAPI.facets).mock.calls[0];
    expect(facetParams).not.toHaveProperty('sort');
    expect(facetParams).not.toHaveProperty('order');
  });
});

// The command palette's only lever on this view is the URL it lands on, so the params it
// writes have to survive all the way into the request.
describe('RunsView with palette filter params in the URL', () => {
  it('forwards organism, product, and campaign to the runs request', async () => {
    mocks.searchParams = new URLSearchParams('organism=E.+coli&product=mAb-1&campaign=C-7');

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ organism: 'E. coli', product: 'mAb-1', campaign: 'C-7' }),
        expect.anything()
      )
    );
  });
});

// A page of results is a link worth sending, and the back button has to be able to walk
// back through the pages a reader visited (#538).
describe('RunsView with a page in the URL', () => {
  const PAGE_RUN = {
    id: 'page-run',
    name: 'Page Run',
    status: 'completed',
    created_at: '2026-01-01T00:00:00Z',
  };

  it('opens on the page the URL names', async () => {
    mocks.searchParams = new URLSearchParams('page=3');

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
      runs: [PAGE_RUN] as never,
      total,
      limit: 50,
      offset: params?.offset ?? 0,
    }));
  }

  it('pushes the page it moves to onto the URL', async () => {
    mocks.searchParams = new URLSearchParams();
    listOnePageOf(120);

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: /next/i }));

    // Pushed, so Back returns to page 1 rather than leaving the list (#538).
    expect(mocks.push).toHaveBeenLastCalledWith('/runs?page=2');
    expect(mocks.replace).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 50 }),
        expect.anything()
      )
    );
  });

  it('keeps the filters in the URL when it pages', async () => {
    mocks.searchParams = new URLSearchParams('program=Upstream');
    listOnePageOf(120);

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: /next/i }));

    expect(mocks.push).toHaveBeenLastCalledWith('/runs?program=Upstream&page=2');
  });

  // The correction is the list's, not the reader's. A pushed entry would leave the
  // unreachable page one Back away, and landing on it would correct again -- Back trapped.
  it('replaces, without a history entry, when it corrects a page past the end', async () => {
    mocks.searchParams = new URLSearchParams('page=99');
    listOnePageOf(120);

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(mocks.replace).toHaveBeenLastCalledWith('/runs?page=3'));
    expect(mocks.push).not.toHaveBeenCalled();
  });
});

// The scale column is on screen, and the facet has four populated buckets, so the filter
// bar has to offer it (#538).
describe('RunsView scale filter', () => {
  it('forwards a URL scale as equal min and max bounds', async () => {
    mocks.searchParams = new URLSearchParams('scale_l=250');

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ scale_l_min: 250, scale_l_max: 250 }),
        expect.anything()
      )
    );
  });

  it('offers the populated scale buckets in the filter builder', async () => {
    mocks.searchParams = new URLSearchParams();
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
    mocks.searchParams = new URLSearchParams('scale_l=big');

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(runsAPI.list).toHaveBeenLastCalledWith(
      expect.not.objectContaining({ scale_l_min: expect.anything() }),
      expect.anything()
    );
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
  });
});

// Run detail links here, so `/runs?experiment_id=` has to arrive as a filter and say so.
describe('RunsView with an experiment_id in the URL', () => {
  it('forwards experiment_id to the runs request', async () => {
    mocks.searchParams = new URLSearchParams(`experiment_id=${EXPERIMENT_ID}`);

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ experiment_id: EXPERIMENT_ID }),
        expect.anything()
      )
    );
  });

  it('shows a removable chip naming the filtered experiment', async () => {
    mocks.searchParams = new URLSearchParams(`experiment_id=${EXPERIMENT_ID}`);

    renderWithProviders(<RunsView />);

    expect(await screen.findByTestId('filter-chip-experiment')).toHaveTextContent(
      'ExperimentisGlucose feed screen'
    );

    await userEvent.click(
      screen.getByRole('button', { name: 'Remove filter: experiment is Glucose feed screen' })
    );

    // Debounced, so the assertion waits the write out rather than asserting on the click.
    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith('/runs'));
    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.not.objectContaining({ experiment_id: EXPERIMENT_ID }),
        expect.anything()
      )
    );
  });

  it('falls back to a prefix of the id when the name is not in the page it read', async () => {
    mocks.searchParams = new URLSearchParams(`experiment_id=${EXPERIMENT_ID}`);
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
    mocks.searchParams = new URLSearchParams('experiment_id=not-a-uuid');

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
    mocks.searchParams = new URLSearchParams(`experiment_id=${EXPERIMENT_ID}`);
    vi.mocked(experimentsAPI.list).mockRejectedValue(new Error('names unavailable'));

    renderWithProviders(<RunsView />);

    expect(await screen.findByTestId('filter-chip-experiment')).toHaveTextContent('ffffffff');
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
  });

  it('drops the experiment filter with Clear all', async () => {
    mocks.searchParams = new URLSearchParams(`experiment_id=${EXPERIMENT_ID}&status=completed`);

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
    mocks.searchParams = new URLSearchParams();

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(experimentsAPI.list).not.toHaveBeenCalled();
  });
});

// Every applied filter is a chip, and every chip is in the URL: that round trip is what
// replaced a "More filters" popover whose contents disappeared when it closed.
describe('RunsView filter chips and the URL', () => {
  it('turns three URL filters into three chips', async () => {
    mocks.searchParams = new URLSearchParams(
      'status=completed&status=failed&site=Basel+pilot&started_after=2024-07-01'
    );

    renderWithProviders(<RunsView />);

    const chips = await screen.findByTestId('runs-filter-chips');
    expect(chips.querySelectorAll('[data-testid^="filter-chip-"]')).toHaveLength(3);
    expect(screen.getByTestId('filter-chip-status')).toHaveTextContent('Completed, Failed');
    expect(screen.getByTestId('filter-chip-site')).toHaveTextContent('Basel pilot');
    expect(screen.getByTestId('filter-chip-started-after')).toHaveTextContent('2024-07-01');
  });

  it('forwards repeated statuses and the started window to the request', async () => {
    mocks.searchParams = new URLSearchParams(
      'status=completed&status=failed&started_after=2024-07-01&started_before=2025-07-01'
    );

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({
          status: ['completed', 'failed'],
          started_after: '2024-07-01',
          started_before: '2025-07-01',
        }),
        expect.anything()
      )
    );
  });

  // The backend parses these as datetimes and 422s on anything else, which would replace
  // the list with an error card and hide the chip that could undo it (#470's trap).
  it('drops a malformed started bound instead of turning the list into an error', async () => {
    mocks.searchParams = new URLSearchParams('started_after=last-tuesday');

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(runsAPI.list).toHaveBeenLastCalledWith(
      expect.not.objectContaining({ started_after: expect.anything() }),
      expect.anything()
    );
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
  });

  it('writes a chip removal back to the URL', async () => {
    mocks.searchParams = new URLSearchParams('status=completed&site=Basel+pilot');

    renderWithProviders(<RunsView />);

    await userEvent.click(
      await screen.findByRole('button', { name: 'Remove filter: status is Completed' })
    );

    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith('/runs?site=Basel+pilot'));
  });

  it('adds a status filter from the builder and puts it in the URL', async () => {
    mocks.searchParams = new URLSearchParams();

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Status/ }));
    await userEvent.click(await screen.findByRole('option', { name: 'Status is…' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Aborted' }));

    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith('/runs?status=aborted'));
    expect(screen.getByTestId('filter-chip-status')).toHaveTextContent('Aborted');
  });

  // Nobody knows an experiment by its UUID. The reader picks a name; the id is what
  // travels, so the URL and the request are unchanged by this step existing.
  it('picks an experiment by name and puts its id in the URL', async () => {
    mocks.searchParams = new URLSearchParams();

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Experiment/ }));

    expect(screen.queryByLabelText('Experiment id')).toBeNull();
    await userEvent.click(await screen.findByRole('option', { name: /Glucose feed screen/ }));

    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith(`/runs?experiment_id=${EXPERIMENT_ID}`)
    );
    expect(await screen.findByTestId('filter-chip-experiment')).toHaveTextContent(
      'Glucose feed screen'
    );
  });

  // The id is still a way in for anyone who arrived holding one, it is just never the
  // thing on screen.
  it('still finds an experiment by a pasted id', async () => {
    mocks.searchParams = new URLSearchParams();

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Experiment/ }));
    await userEvent.type(
      await screen.findByRole('combobox', { name: 'Choose an experiment' }),
      EXPERIMENT_ID
    );

    expect(await screen.findByRole('option', { name: /Glucose feed screen/ })).toBeInTheDocument();
  });

  it('says the experiments are still being read rather than that there are none', async () => {
    mocks.searchParams = new URLSearchParams();
    vi.mocked(experimentsAPI.list).mockReturnValue(new Promise(() => {}));

    renderWithProviders(<RunsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Experiment/ }));

    expect(await screen.findByText('Reading experiments…')).toBeInTheDocument();
    expect(screen.queryByText('No experiments in this workspace.')).toBeNull();
  });
});

// A metric column is a reading choice worth sending, so it round-trips through the URL
// and falls back to whatever this browser last chose.
describe('RunsView metric columns and the URL', () => {
  it('asks the summary route for the columns the URL names', async () => {
    mocks.searchParams = new URLSearchParams('column=titer:last&column=vcd:max');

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
    mocks.searchParams = new URLSearchParams('column=titer:median&column=vcd:max');

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.summary).toHaveBeenCalled());
    expect(runsAPI.summary).toHaveBeenLastCalledWith(
      expect.objectContaining({ columns: ['metric:vcd:max'] }),
      expect.anything()
    );
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
  });

  // One summary call for the whole page, not one per row.
  it('asks for every run on the page in a single call', async () => {
    mocks.searchParams = new URLSearchParams();
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: Array.from({ length: 12 }, (_, index) => ({
        id: `run-${index}`,
        name: `Run ${index}`,
        status: 'completed',
        created_at: '2026-01-01T00:00:00Z',
      })) as never,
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

// A URL from outside — a palette jump, a Back to a link written before the columns were
// chosen — names no columns and therefore has no opinion about them. Dropping the stored
// set there reads as a glitch, because a hard reload brings them straight back.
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
    mocks.searchParams = new URLSearchParams();

    const { rerender } = renderWithProviders(<RunsView />);
    await waitFor(() =>
      expect(runsAPI.summary).toHaveBeenCalledWith(
        expect.objectContaining({ columns: ['metric:titer:last'] }),
        expect.anything()
      )
    );

    // The palette lands on /runs?program=… — the same mounted component, a new URL.
    mocks.searchParams = new URLSearchParams('program=Upstream');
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

// A column a reader added is a column they can take away. Until the picker was a toggle
// there was no way out of one: re-picking did nothing and localStorage put it back on the
// next bare `/runs` (#570).
describe('RunsView taking a metric column away', () => {
  const TITER = {
    code: 'titer',
    display_name: 'Titer',
    is_active: true,
    default_unit_id: null,
    measurement_category: 'offline_assay',
  };

  /** A localStorage that answers, so the "last column clears the entry" case can read it. */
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

  /** The last URL the view asked the router to write, whatever it wrote it through. */
  function lastUrl(): string {
    const calls = [...mocks.replace.mock.calls, ...mocks.push.mock.calls];
    return String(calls.at(-1)?.[0] ?? '');
  }

  beforeEach(() => {
    vi.mocked(metricsAPI.list).mockResolvedValue({
      metrics: [TITER],
      total: 1,
      limit: 200,
      offset: 0,
    } as never);
  });

  it('unticks a column in the picker and drops it from the URL', async () => {
    stubStorage([['runs_metric_columns', JSON.stringify(['titer:last'])]]);
    mocks.searchParams = new URLSearchParams('column=titer:last');

    renderWithProviders(<RunsView />);
    await waitFor(() => expect(runsAPI.summary).toHaveBeenCalled());

    await userEvent.click(await screen.findByRole('button', { name: 'Add column' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Titer/ }));

    // The row is a checkbox now, and it is already ticked: this column is on the table.
    const row = await screen.findByRole('option', { name: /Titer · last/ });
    expect(row).toHaveAttribute('aria-selected', 'true');

    await userEvent.click(row);

    await waitFor(() => expect(lastUrl()).not.toContain('column=titer'));
    vi.unstubAllGlobals();
  });

  it('removes a column from its header in one click', async () => {
    stubStorage([['runs_metric_columns', JSON.stringify(['titer:last'])]]);
    mocks.searchParams = new URLSearchParams('column=titer:last');

    renderWithProviders(<RunsView />);
    await waitFor(() => expect(runsAPI.summary).toHaveBeenCalled());

    await userEvent.click(await screen.findByRole('button', { name: /^Remove the Titer/ }));

    await waitFor(() => expect(lastUrl()).not.toContain('column=titer'));
    vi.unstubAllGlobals();
  });

  // A reader who takes their last column away has asked for the plain list back. Storing
  // `[]` would leave an entry behind that says nothing the absence of one does not.
  it('clears the stored set when the last column goes', async () => {
    const store = stubStorage([['runs_metric_columns', JSON.stringify(['titer:last'])]]);
    mocks.searchParams = new URLSearchParams('column=titer:last');

    renderWithProviders(<RunsView />);
    await waitFor(() => expect(runsAPI.summary).toHaveBeenCalled());

    await userEvent.click(await screen.findByRole('button', { name: /^Remove the Titer/ }));

    await waitFor(() => expect(store.has('runs_metric_columns')).toBe(false));
    vi.unstubAllGlobals();
  });
});
