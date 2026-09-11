import { createTestQueryClient } from '@/__tests__/query-client';
import {
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { QueryClientProvider } from '@tanstack/react-query';
import { type RenderOptions, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ThemeProvider } from 'next-themes';
import type { ReactElement, ReactNode } from 'react';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

const mockReplace = vi.fn();
let mockSearchParams = new URLSearchParams();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: vi.fn() }),
  usePathname: () => '/analytics/compare',
  useSearchParams: () => mockSearchParams,
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { get: vi.fn(), list: vi.fn(), compare: vi.fn(), facets: vi.fn(), getEvents: vi.fn() },
}));

vi.mock('@/lib/api/endpoints/metrics', () => ({
  metricsAPI: { list: vi.fn() },
}));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
}));

// happy-dom cannot paint a canvas, and none of these assertions are about pixels.
vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="echarts" />,
}));

import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { runsAPI } from '@/lib/api/endpoints/runs';
import CompareView from '../compare-view';

const RUN_A = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const RUN_B = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

function runSummary(id: string, name: string) {
  return {
    id,
    name,
    status: 'completed',
    created_at: '2026-08-18T00:00:00Z',
    run_start_ts_utc: '2026-08-18T00:00:00Z',
    duration_hours: 48,
    program: 'FP-MAB-411',
    site: 'Singapore MSAT',
  };
}

function series(runId: string, overrides: Record<string, unknown> = {}) {
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(runId, { unit_symbol: 'g/L' }),
    series_id: 'product_concentration',
    run_id: runId,
    variable_name: 'product_concentration',
    variable_display_name: 'Product Concentration (g/L)',
    unit: 'g/L',
    points: [
      {
        observation_origin: fixtureOrigin(),
        time_hours: 0,
        ts_utc: '2026-08-18T00:00:00Z',
        value: 1,
        quality: 'good',
      },
      {
        observation_origin: fixtureOrigin(),
        time_hours: 24,
        ts_utc: '2026-08-19T00:00:00Z',
        value: 4,
        quality: 'good',
      },
    ],
    point_count: 2,
    original_point_count: 2,
    downsampled: false,
    median_interval_hours: 24,
    gap_after: [false, false],
    ...overrides,
  };
}

function comparison(entries: ReturnType<typeof series>[], runIds: string[] = [RUN_A, RUN_B]) {
  return {
    eligibility_exclusions: [],
    series_representation: 'acquisition-v1' as const,
    input_revisions: runIds.map((runId) => ({ run_id: runId, data_revision: '0' })),
    catalog_fingerprint: 'a'.repeat(64),
    fingerprint: 'b'.repeat(64),
    request: { run_ids: runIds, alignment: 'relative', max_points_per_series: 2000 },
    alignment: { mode: 'relative', x_field: 'time_hours', sparse: true, interpolation: 'none' },
    runs: runIds.map((id) => runSummary(id, id === RUN_A ? 'run_a' : 'run_b')),
    metrics: [
      {
        variable_name: 'product_concentration',
        variable_display_name: 'Product Concentration (g/L)',
        units: ['g/L'],
        run_ids: runIds,
      },
    ],
    series: entries,
    missing_series: [],
    quality_exclusions: [],
    warnings: [],
  };
}

function renderView(ui: ReactElement, options?: Omit<RenderOptions, 'wrapper'>) {
  const client = createTestQueryClient();
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={client}>
        <ThemeProvider attribute="class" defaultTheme="light">
          {children}
        </ThemeProvider>
      </QueryClientProvider>
    );
  }
  return render(ui, { wrapper: Wrapper, ...options });
}

// Radix Select needs pointer capture and scrollIntoView, which happy-dom lacks; without them the listbox never opens.
beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => undefined;
  Element.prototype.releasePointerCapture = () => undefined;
  Element.prototype.scrollIntoView = () => undefined;
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(runsAPI.get).mockImplementation(
    async (runId) =>
      ({ id: runId, data_revision: '0', catalog_fingerprint: 'a'.repeat(64) }) as never
  );
  window.localStorage.clear();
  mockSearchParams = new URLSearchParams(`runs=${RUN_A},${RUN_B}`);
  vi.mocked(runsAPI.list).mockResolvedValue({
    runs: [runSummary(RUN_A, 'run_a'), runSummary(RUN_B, 'run_b')],
    total: 2,
    limit: 50,
    offset: 0,
  } as never);
  vi.mocked(runsAPI.facets).mockResolvedValue({
    total: 2,
    facets: {
      program: { buckets: [{ value: 'FP-MAB-411', count: 2 }], missing_count: 0 },
      site: { buckets: [{ value: 'Singapore MSAT', count: 2 }], missing_count: 0 },
    },
  } as never);
  vi.mocked(runsAPI.getEvents).mockResolvedValue({ run_id: RUN_A, events: [], total: 0 } as never);
  vi.mocked(metricsAPI.list).mockResolvedValue({
    metrics: [{ code: 'product_concentration', measurement_category: 'process_variable' }],
    total: 1,
  } as never);
  vi.mocked(runsAPI.compare).mockResolvedValue(comparison([series(RUN_A), series(RUN_B)]) as never);
});

describe('CompareView', () => {
  it('refetches the diagnostic quality set and explains exclusions', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...comparison([series(RUN_A)]),
      quality_exclusions: [
        {
          descriptor: fixtureDescriptor(RUN_A),
          run_id: RUN_A,
          variable_name: 'product_concentration',
          unit: 'g/L',
          quality: 'bad',
          count: 12,
        },
      ],
    } as never);
    const view = renderView(<CompareView />);
    await screen.findByText('12 rows excluded by quality');
    expect(
      screen.getByText(/product_concentration.*\(g\/L\).*12 bad rows excluded/)
    ).toBeInTheDocument();
    await user.click(screen.getByLabelText('Include invalidated data'));
    mockSearchParams = new URLSearchParams(
      (mockReplace.mock.lastCall?.[0] as string).split('?')[1]
    );
    expect(mockSearchParams.get('invalidated')).toBe('1');
    view.rerender(<CompareView />);
    await waitFor(() =>
      expect(runsAPI.compare).toHaveBeenCalledWith(
        expect.objectContaining({ quality: ['good', 'suspect', 'bad'] }),
        expect.anything()
      )
    );
    expect(screen.getByText(/Diagnostic mode includes invalidated data/)).toBeInTheDocument();
  });

  it('reserves the panels the catalog resolved to, not a fixed four', async () => {
    vi.mocked(runsAPI.compare).mockImplementation(((body: { max_points_per_series?: number }) =>
      body.max_points_per_series === 10
        ? Promise.resolve(comparison([series(RUN_A), series(RUN_B)]))
        : new Promise(() => undefined)) as never);
    renderView(<CompareView />);

    await screen.findByTestId('compare-skeleton');
    // Re-queried: the skeleton remounts when the resolved count arrives.
    await waitFor(() =>
      expect(
        within(screen.getByTestId('compare-skeleton')).getAllByTestId('metric-panel-skeleton')
      ).toHaveLength(1)
    );
  });

  it('opens on the grid, with one panel holding the whole cohort', async () => {
    renderView(<CompareView />);

    await screen.findByTestId('cohort-panel-grid');
    expect(screen.getAllByTestId('metric-panel')).toHaveLength(1);
    expect(screen.getByTestId('metric-panel')).toHaveTextContent('2 runs');
  });

  it('makes the cohort strip the legend, one chip per run', async () => {
    renderView(<CompareView />);

    await screen.findByTestId('cohort-strip');
    expect(screen.getAllByTestId('cohort-chip')).toHaveLength(2);
    expect(screen.getByTestId('cohort-strip')).toHaveTextContent(
      '2 of 12 runs · colour is the run'
    );
  });

  it('removes a run from the URL when its chip is dismissed', async () => {
    const user = userEvent.setup();
    renderView(<CompareView />);
    await screen.findByTestId('cohort-strip');

    await user.click(screen.getByRole('button', { name: 'Remove run_a from the cohort' }));

    expect(mockReplace).toHaveBeenCalledWith(`/analytics/compare?runs=${RUN_B}`);
  });

  it('asks for relative time anchored on inoculation by default', async () => {
    renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');

    expect(runsAPI.compare).toHaveBeenCalledWith(
      expect.objectContaining({ alignment: 'relative', event_anchor: 'inoculation' }),
      expect.anything()
    );
  });

  it('re-requests on the named event when the alignment changes, and writes the URL', async () => {
    const user = userEvent.setup();
    renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');

    await user.click(screen.getByTestId('alignment-select'));
    await user.click(await screen.findByRole('option', { name: /Align to induction/ }));

    expect(mockReplace).toHaveBeenCalledWith(expect.stringContaining('align=induction'));
  });

  it('leaves the default alignment out of the URL', async () => {
    const user = userEvent.setup();
    mockSearchParams = new URLSearchParams(`runs=${RUN_A},${RUN_B}&align=induction`);
    renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');

    await user.click(screen.getByTestId('alignment-select'));
    await user.click(await screen.findByRole('option', { name: /Align to inoculation/ }));

    expect(mockReplace).toHaveBeenCalledWith(expect.not.stringContaining('align='));
  });

  it('names the aggregation after the unit in a summary header', async () => {
    renderView(<CompareView />);
    const table = await screen.findByTestId('cohort-summary-table');

    expect(
      within(table).getByRole('columnheader', { name: /Product Concentration/ })
    ).toHaveTextContent(/Product Concentration\s*g\/L\s*· last/);
  });

  it('sorts on a numeric header, and says which way in aria-sort', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.compare).mockResolvedValue(
      comparison([
        series(RUN_A),
        series(RUN_B, {
          points: [
            {
              observation_origin: fixtureOrigin(),
              time_hours: 0,
              ts_utc: '2026-08-18T00:00:00Z',
              value: 1,
              quality: 'good',
            },
            {
              observation_origin: fixtureOrigin(),
              time_hours: 24,
              ts_utc: '2026-08-19T00:00:00Z',
              value: 9,
              quality: 'good',
            },
          ],
        }),
      ]) as never
    );
    renderView(<CompareView />);
    const table = await screen.findByTestId('cohort-summary-table');
    const order = () =>
      within(table)
        .getAllByRole('row')
        .slice(1)
        .map((row) => within(row).getAllByRole('cell')[0].textContent);

    expect(order()).toEqual(['run_a', 'run_b']);
    const header = within(table).getByRole('columnheader', { name: /Product Concentration/ });
    expect(header).not.toHaveAttribute('aria-sort');

    await user.click(within(header).getByRole('button', { name: /Product Concentration/ }));

    expect(order()).toEqual(['run_b', 'run_a']);
    expect(header).toHaveAttribute('aria-sort', 'descending');

    await user.click(within(header).getByRole('button', { name: /Product Concentration/ }));

    expect(order()).toEqual(['run_a', 'run_b']);
    expect(header).toHaveAttribute('aria-sort', 'ascending');
  });

  it('reads the pre-decimation count in the raw points column', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue(
      comparison([
        series(RUN_A, { original_point_count: 5214, downsampled: true }),
        series(RUN_B, { original_point_count: 5214, downsampled: true }),
      ]) as never
    );
    renderView(<CompareView />);
    const table = await screen.findByTestId('cohort-summary-table');

    expect(within(table).getAllByText('5,214')).toHaveLength(2);
  });

  it('names a run that did not load and counts what rendered', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue(comparison([series(RUN_A)]) as never);
    renderView(<CompareView />);

    const banner = await screen.findByTestId('failed-run-banner');
    expect(banner).toHaveTextContent('run_b did not load.');
    expect(banner).toHaveTextContent('1 of 2 runs are plotted');
    const chips = within(screen.getByTestId('cohort-strip')).getAllByTestId('cohort-chip');
    expect(chips.find((chip) => chip.dataset.runId === RUN_B)).toHaveAttribute(
      'data-failed',
      'true'
    );
  });

  it('explains an excluded run in the axis note instead of calling it failed', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...comparison([series(RUN_A)]),
      missing_series: [
        {
          descriptor: null,
          run_id: RUN_B,
          variable_name: 'product_concentration',
          reason: 'missing_anchor',
        },
      ],
      warnings: [
        {
          code: 'missing_anchor',
          message: `Run '${RUN_B}' is missing event anchor 'inoculation'.`,
          detail: { run_id: RUN_B, event_anchor: 'inoculation' },
        },
      ],
    } as never);
    renderView(<CompareView />);

    const note = await screen.findByTestId('compare-exclusion-missing_anchor');
    expect(note).toHaveTextContent('run_b has no inoculation event');
    expect(screen.queryByTestId('failed-run-banner')).not.toBeInTheDocument();
  });

  it('still reports timestampless points when no series was excluded for them', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...comparison([series(RUN_A), series(RUN_B)]),
      warnings: [
        {
          code: 'missing_absolute_timestamps',
          message: 'Absolute alignment uses persisted measurement ts_utc values.',
          detail: { run_id: RUN_A, variable_name: 'product_concentration' },
        },
      ],
    } as never);
    renderView(<CompareView />);

    expect(
      await screen.findByTestId('compare-diagnostic-missing_absolute_timestamps')
    ).toBeInTheDocument();
  });

  it('reads "not loaded" in a failed run’s cells, never a dash', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue(comparison([series(RUN_A)]) as never);
    renderView(<CompareView />);
    const table = await screen.findByTestId('cohort-summary-table');

    expect(within(table).getByText('not loaded')).toBeInTheDocument();
  });

  it('sends every run a link names past the cap, rather than plotting a silent subset', async () => {
    const ids = Array.from(
      { length: 13 },
      (_, index) => `${index.toString(16)}0000000-0000-4000-8000-000000000000`
    );
    mockSearchParams = new URLSearchParams(`runs=${ids.join(',')}`);
    renderView(<CompareView />);

    await waitFor(() => expect(runsAPI.compare).toHaveBeenCalled());
    expect(vi.mocked(runsAPI.compare).mock.calls[0][0]).toMatchObject({ run_ids: ids });
  });

  it('offers one action and one sentence when nothing is picked', async () => {
    mockSearchParams = new URLSearchParams();
    renderView(<CompareView />);

    const empty = await screen.findByTestId('compare-empty-state');
    expect(empty).toHaveTextContent('Pick 2–12 runs to compare');
    expect(within(empty).getAllByRole('button', { name: /Add runs/ })).toHaveLength(1);
  });

  it('applies a cohort from the sheet in one write, not one per checkbox', async () => {
    const user = userEvent.setup();
    mockSearchParams = new URLSearchParams(`runs=${RUN_A}`);
    renderView(<CompareView />);
    await screen.findByTestId('cohort-strip');

    await user.click(screen.getByTestId('header-add-runs'));
    const sheet = await screen.findByTestId('add-runs-sheet');
    const rows = within(sheet).getAllByTestId('run-result-row');
    await user.click(rows[1]);
    await user.click(within(sheet).getByTestId('apply-cohort'));

    expect(mockReplace).toHaveBeenCalledTimes(1);
  });

  it('opens Add runs at the design’s 400, not the sheet default', async () => {
    const user = userEvent.setup();
    renderView(<CompareView />);
    await screen.findByTestId('cohort-strip');

    await user.click(screen.getByTestId('header-add-runs'));
    const sheet = await screen.findByTestId('add-runs-sheet');

    expect(sheet).toHaveClass('data-[side=right]:sm:max-w-[400px]');
    expect(sheet).not.toHaveClass('data-[side=right]:sm:max-w-sm');
    expect(sheet).not.toHaveClass('data-[side=right]:w-3/4');
  });

  it('opens Add runs without a Radix description warning', async () => {
    const user = userEvent.setup();
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    const error = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    renderView(<CompareView />);
    await screen.findByTestId('cohort-strip');

    await user.click(screen.getByTestId('header-add-runs'));
    const sheet = await screen.findByTestId('add-runs-sheet');

    expect(sheet).toHaveAttribute('aria-describedby');
    const said = [...warn.mock.calls, ...error.mock.calls].flat().join(' ');
    expect(said).not.toMatch(/Description|aria-describedby/);
    warn.mockRestore();
    error.mockRestore();
  });

  it('shows the design’s panel footnote with the counts the server sent', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue(
      comparison([
        series(RUN_A, { original_point_count: 5214, downsampled: true }),
        series(RUN_B, { original_point_count: 5214, downsampled: true }),
      ]) as never
    );
    renderView(<CompareView />);

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveTextContent('showing 2 of 5,214 points per run · extrema preserved');
  });

  it('excludes a run whose stored unit is not the panel’s, and names it', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue(
      comparison([series(RUN_A), series(RUN_B, { unit: 'mg/L' })]) as never
    );
    renderView(<CompareView />);

    const panel = await screen.findByTestId('metric-panel');
    await waitFor(() => expect(panel).toHaveTextContent('1 run'));
    expect(panel).toHaveTextContent('1 series excluded from this axis: run_b reports mg/L');
  });
});
