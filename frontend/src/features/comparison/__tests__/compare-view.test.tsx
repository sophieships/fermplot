import { focusManager } from '@tanstack/react-query';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { emptyRunFacets, runDetailFixture } from '@/__tests__/fixtures/run';
import { fixtureDescriptor, fixtureOrigin } from '@/lib/validation/__tests__/series-fixtures';

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: {
        get: vi.fn(),
        list: vi.fn(),
        compare: vi.fn(),
        facets: vi.fn(),
        getEvents: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({
      metricsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>
);

const session = vi.hoisted(() => ({ role: undefined as string | undefined }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    isWorkspaceReady: true,
    principal: session.role ? { active_workspace: { id: 'w', role: session.role } } : null,
  }),
}));

// happy-dom cannot paint a canvas, so the options handed to ECharts, and the patches merged
// into a live chart through its instance, are what gets asserted.
const charted = vi.hoisted(() => ({ options: [] as unknown[], patches: [] as unknown[] }));
vi.mock('echarts-for-react/lib/core', async () => {
  const { useLayoutEffect } = await import('react');
  return {
    default: function EChartsMock({
      option,
      onChartReady,
    }: {
      option: unknown;
      onChartReady?: (chart: unknown) => void;
    }) {
      charted.options.push(option);
      useLayoutEffect(() => {
        onChartReady?.({
          setOption: (patch: unknown) => charted.patches.push(patch),
          isDisposed: () => false,
          getOption: () => ({ dataZoom: [{ start: 0, end: 100 }] }),
          dispatchAction: () => undefined,
          resize: () => undefined,
        });
      }, [onChartReady]);
      return <div data-testid="echarts" />;
    },
  };
});

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { type RunComparisonSeries, runsAPI } from '@/lib/api/endpoints/runs';
import CompareView from '../compare-view';
import { rememberCohort } from '../lib/recent-cohorts';
import { comparison, RUN_A, RUN_B, renderView, runSummary, series } from './compare-view-fixtures';

const RUN_C = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

// Radix Select needs pointer capture and scrollIntoView, which happy-dom lacks; without them the listbox never opens.
beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => undefined;
  Element.prototype.releasePointerCapture = () => undefined;
  Element.prototype.scrollIntoView = () => undefined;
});

const settleChart = () => act(async () => void (await vi.advanceTimersByTimeAsync(1000)));

function fakeTimerUser() {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  return userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
}

async function followUrl({ router }: Awaited<ReturnType<typeof renderView>>) {
  await settleChart();
  return new URLSearchParams(router.state.location.searchStr);
}

afterEach(() => {
  vi.useRealTimers();
});

beforeEach(() => {
  vi.clearAllMocks();
  session.role = undefined;
  vi.mocked(runsAPI.get).mockImplementation(async (runId) =>
    runDetailFixture({ id: runId, data_revision: '0', catalog_fingerprint: 'a'.repeat(64) })
  );
  window.localStorage.clear();
  vi.mocked(runsAPI.list).mockImplementation(async (params) => {
    const ids = params?.ids ?? [RUN_A, RUN_B];
    return {
      runs: ids.map((id) => ({ ...runSummary(id, `run_${id[0]}`), data_revision: '0' })),
      total: ids.length,
      limit: 50,
      offset: 0,
    };
  });
  vi.mocked(runsAPI.facets).mockResolvedValue({
    total: 2,
    facets: {
      ...emptyRunFacets,
      program: { buckets: [{ value: 'FP-MAB-411', count: 2 }], missing_count: 0 },
      site: { buckets: [{ value: 'Singapore MSAT', count: 2 }], missing_count: 0 },
    },
  });
  vi.mocked(runsAPI.getEvents).mockResolvedValue({ run_id: RUN_A, events: [], total: 0 });
  vi.mocked(metricsAPI.list).mockResolvedValue({
    metrics: [{ code: 'product_concentration', measurement_category: 'process_variable' }],
    total: 1,
  } as never);
  vi.mocked(runsAPI.compare).mockResolvedValue(comparison([series(RUN_A), series(RUN_B)]));
});

describe('CompareView', () => {
  it('offers a viewer no way to save the comparison as an artifact', async () => {
    session.role = 'viewer';
    await renderView(<CompareView />);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Copy link' })).toBeEnabled());
    expect(screen.queryByRole('button', { name: 'Save as artifact' })).not.toBeInTheDocument();
  });

  it('offers a technician to save the comparison as an artifact', async () => {
    session.role = 'technician';
    await renderView(<CompareView />);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Copy link' })).toBeEnabled());
    expect(screen.getByRole('button', { name: 'Save as artifact' })).toBeEnabled();
  });

  it('shows a metrics failure and retries the catalog request', async () => {
    vi.mocked(runsAPI.compare).mockRejectedValue(new Error('metrics unavailable'));
    await renderView(<CompareView />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('metrics unavailable');
    const before = vi.mocked(runsAPI.compare).mock.calls.length;
    await userEvent.setup().click(within(alert).getByRole('button', { name: 'Retry' }));
    await waitFor(() =>
      expect(vi.mocked(runsAPI.compare).mock.calls.length).toBeGreaterThan(before)
    );
  });

  it('refetches the diagnostic quality set and explains exclusions', async () => {
    const user = fakeTimerUser();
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
    });
    const view = await renderView(<CompareView />);
    await screen.findByText('12 rows excluded by quality');
    expect(
      screen.getByText(/product_concentration.*\(g\/L\).*12 bad rows excluded/)
    ).toBeInTheDocument();
    await user.click(screen.getByLabelText('Include invalidated data'));
    expect((await followUrl(view)).get('invalidated')).toBe('1');
    await waitFor(() =>
      expect(runsAPI.compare).toHaveBeenCalledWith(
        expect.objectContaining({ quality: ['good', 'suspect', 'bad'] }),
        expect.anything()
      )
    );
    expect(screen.getByText(/Diagnostic mode includes invalidated data/)).toBeInTheDocument();
  });

  it('reserves the panels the catalog resolved to, not a fixed four', async () => {
    vi.mocked(runsAPI.compare).mockImplementation((body: { max_points_per_series?: number }) =>
      body.max_points_per_series === 10
        ? Promise.resolve(comparison([series(RUN_A), series(RUN_B)]))
        : new Promise(() => undefined)
    );
    await renderView(<CompareView />);

    await screen.findByTestId('compare-skeleton');
    // Re-queried: the skeleton remounts when the resolved count arrives.
    await waitFor(() =>
      expect(
        within(screen.getByTestId('compare-skeleton')).getAllByTestId('metric-panel-skeleton')
      ).toHaveLength(1)
    );
  });

  it('fades the other runs in the live panels from a chip, without rebuilding them', async () => {
    const user = userEvent.setup();
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    const lineOpacities = () => {
      const patch = charted.patches.at(-1) as {
        series: { type: string; name: string; lineStyle?: { opacity?: number } }[];
      };
      return patch.series
        .filter((entry) => entry.type === 'line' && entry.name.startsWith('run_'))
        .map((entry) => [entry.name, entry.lineStyle?.opacity]);
    };
    const chip = screen.getByRole('button', { name: 'Highlight run_b in every chart' });
    const optionsBefore = charted.options.length;
    const builtBefore = new Set(charted.options);

    await user.hover(chip);
    expect(lineOpacities()).toEqual([
      ['run_a', 0.15],
      ['run_b', 1],
    ]);

    await user.click(chip);
    await user.unhover(chip);
    expect(lineOpacities()).toEqual([
      ['run_a', 0.15],
      ['run_b', 1],
    ]);

    await user.click(chip);
    await user.unhover(chip);
    expect(lineOpacities()).toEqual([
      ['run_a', 1],
      ['run_b', 1],
    ]);
    // Re-renders hand ECharts an option it already had, so the panel keeps its zoom.
    expect(charted.options.slice(optionsBefore).filter((o) => !builtBefore.has(o))).toEqual([]);
  });

  it('opens the cohort grid with its legend and inoculation alignment', async () => {
    await renderView(<CompareView />);

    await screen.findByTestId('cohort-panel-grid');
    expect(screen.getAllByTestId('metric-panel')).toHaveLength(1);
    expect(screen.getAllByTestId('cohort-chip')).toHaveLength(2);
    expect(screen.getByTestId('cohort-strip')).toHaveTextContent('2 of 12 runs');
    expect(runsAPI.compare).toHaveBeenCalledWith(
      expect.objectContaining({ alignment: 'relative', event_anchor: 'inoculation' }),
      expect.anything()
    );
  });

  it('rereads the inputs on window focus without raising a banner', async () => {
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    const before = vi.mocked(runsAPI.compare).mock.calls.length;

    await act(async () => window.dispatchEvent(new Event('focus')));

    await waitFor(() =>
      expect(vi.mocked(runsAPI.compare).mock.calls.length).toBeGreaterThan(before)
    );
    expect(screen.getByTestId('cohort-panel-grid')).toBeInTheDocument();
    expect(screen.queryByText(/out of date/i)).not.toBeInTheDocument();
  });

  it('keeps the chart and offers a retry when rereading the inputs fails', async () => {
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    vi.mocked(runsAPI.compare).mockRejectedValue(new Error('Network unreachable'));

    await act(async () => window.dispatchEvent(new Event('focus')));

    const notice = await screen.findByTestId('comparison-refresh-error');
    expect(notice).toHaveTextContent('Network unreachable');
    expect(within(notice).getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.getByTestId('cohort-panel-grid')).toBeInTheDocument();
  });

  it('keeps the chart and offers a retry when refreshing the metric list fails', async () => {
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    vi.mocked(runsAPI.compare).mockImplementation((body: { max_points_per_series?: number }) =>
      body.max_points_per_series === 10
        ? Promise.reject(new Error('metrics unavailable'))
        : Promise.resolve(comparison([series(RUN_A), series(RUN_B)]))
    );

    try {
      await act(async () => focusManager.setFocused(true));
      const notice = await screen.findByTestId('comparison-refresh-error');
      expect(notice).toHaveTextContent('metrics unavailable');
      expect(within(notice).getByRole('button', { name: 'Retry' })).toBeInTheDocument();
      expect(screen.getByTestId('cohort-panel-grid')).toBeInTheDocument();
    } finally {
      focusManager.setFocused(undefined);
    }
  });

  it('removes a run from the URL when its chip is dismissed', async () => {
    const user = userEvent.setup();
    const { router } = await renderView(<CompareView />);
    await screen.findByTestId('cohort-strip');

    await user.click(screen.getByRole('button', { name: 'Remove run_a from the cohort' }));

    await waitFor(() =>
      expect(router.state.location.href).toBe(`/analytics/compare?runs=${RUN_B}`)
    );
    expect(router.history.length).toBe(1);
  });

  it('sends one plotted request for two chip removals made while the chart settles', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const RUN_D = 'dddddddd-dddd-dddd-dddd-dddddddddddd';
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      vi.mocked(runsAPI.compare).mockImplementation(async (body: { run_ids: string[] }) =>
        comparison(
          body.run_ids.map((id) => series(id)),
          body.run_ids
        )
      );
      const plottedRequests = () =>
        vi
          .mocked(runsAPI.compare)
          .mock.calls.map(([body]) => body)
          .filter((body) => body.max_points_per_series === undefined);
      await renderView(<CompareView />, `runs=${RUN_A},${RUN_B},${RUN_C},${RUN_D}`);
      await waitFor(() => expect(plottedRequests()).toHaveLength(1));
      await screen.findByTestId('cohort-panel-grid');

      await user.click(screen.getByRole('button', { name: 'Remove run_a from the cohort' }));
      await act(async () => {
        vi.advanceTimersByTime(400);
      });
      await user.click(screen.getByRole('button', { name: 'Remove run_b from the cohort' }));
      await act(async () => {
        vi.advanceTimersByTime(2000);
      });

      await waitFor(() => expect(plottedRequests()).toHaveLength(2));
      expect(plottedRequests()[1]).toMatchObject({ run_ids: [RUN_C, RUN_D] });
    } finally {
      vi.useRealTimers();
    }
  });

  it('lists the plotted metrics and the window as terms with tabular values', async () => {
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');

    const terms = screen.getAllByRole('term').map((term) => term.textContent);
    expect(terms).toEqual(['Metrics', 'Window']);
    const window = screen.getByTestId('compare-window');
    expect(window).toHaveRole('definition');
    expect(window).toHaveTextContent('0–24 h');
    expect(window).toHaveClass('tabular-nums');
  });

  it('requests and displays the selected alignment, omitting the default from the URL', async () => {
    const user = fakeTimerUser();
    vi.mocked(runsAPI.compare).mockImplementation(async (body) => ({
      ...comparison(
        [RUN_A, RUN_B].map((runId) =>
          series(runId, {
            frame: 'anchor_relative',
            anchor_event_type: body.event_anchor,
            times: series(runId).times.map(
              (hours) => hours - (body.event_anchor === 'induction' ? 6 : 0)
            ),
          })
        )
      ),
      events: {
        [RUN_A]: ['inoculation', 'induction'].map((event_type) => ({
          id: event_type,
          event_type,
          event_ts_utc: '2026-08-18T00:00:00Z',
          time_source: 'manual',
          created_at: '2026-08-18T00:00:00Z',
          created_by: null,
          description: null,
        })),
      },
    }));
    const view = await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    expect(screen.getByTestId('compare-window')).toHaveTextContent('0–24 h');

    await user.click(screen.getByTestId('alignment-select'));
    await user.click(await screen.findByRole('option', { name: /Align to induction/ }));

    expect((await followUrl(view)).get('align')).toBe('induction');
    await waitFor(() =>
      expect(runsAPI.compare).toHaveBeenCalledWith(
        expect.objectContaining({ alignment: 'relative', event_anchor: 'induction' }),
        expect.anything()
      )
    );
    await waitFor(() => expect(screen.getByTestId('compare-window')).toHaveTextContent('-6–18 h'));

    await user.click(screen.getByTestId('alignment-select'));
    await user.click(await screen.findByRole('option', { name: /Align to inoculation/ }));

    expect((await followUrl(view)).has('align')).toBe(false);
    await waitFor(() => expect(screen.getByTestId('compare-window')).toHaveTextContent('0–24 h'));
  });

  describe('summary columns and plotted metrics', () => {
    beforeEach(() => {
      const base = comparison([
        series(RUN_A),
        series(RUN_B, { values: [1, 5] }),
        ...[RUN_A, RUN_B].map((runId) =>
          series(runId, {
            series_id: 'co2_percent',
            variable_name: 'co2_percent',
            variable_display_name: 'Carbon dioxide (%)',
            unit: '%',
            descriptor: fixtureDescriptor(runId, { unit_symbol: '%' }),
          })
        ),
      ]);
      const metrics: typeof base.metrics = [
        ...base.metrics,
        {
          variable_name: 'co2_percent',
          variable_display_name: 'Carbon dioxide (%)',
          units: ['%'],
          measurement_category: 'process_variable',
          run_ids: [RUN_A, RUN_B],
        },
      ];
      vi.mocked(runsAPI.compare).mockImplementation(async (request) => ({
        ...base,
        metrics: metrics.filter(
          (metric) => request.metrics?.includes(metric.variable_name) ?? true
        ),
        series: base.series.filter(
          (entry) => request.metrics?.includes(entry.variable_name) ?? true
        ),
      }));
    });

    it('offers only the metrics plotted by the current preset', async () => {
      const user = userEvent.setup();
      await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&preset=gases`);
      const summary = await screen.findByRole('region', { name: 'Cohort summary' });
      await user.click(within(summary).getByRole('button', { name: 'Add column' }));
      const picker = screen.getByRole('dialog');

      expect(within(picker).getByRole('button', { name: /Carbon dioxide/ })).toBeInTheDocument();
      expect(within(picker).queryByRole('button', { name: /Product Concentration/ })).toBeNull();
    });

    it('keeps an unplotted column and restores its values when replotted', async () => {
      const user = userEvent.setup();
      await renderView(<CompareView />);
      const summary = await screen.findByRole('region', { name: 'Cohort summary' });
      await user.click(within(summary).getByRole('button', { name: 'Add column' }));
      const picker = within(screen.getByRole('dialog'));
      await user.click(picker.getByRole('button', { name: /Product Concentration/ }));
      await user.click(picker.getByRole('button', { name: /^max$/i }));

      await user.click(screen.getByRole('radio', { name: 'Gases' }));
      const unplotted = await screen.findAllByRole(
        'cell',
        { name: 'not plotted' },
        { timeout: 2500 }
      );
      expect(unplotted).toHaveLength(4);
      expect(screen.getByRole('columnheader', { name: /Max Product Concentration/ })).toBeVisible();

      await user.click(screen.getByRole('radio', { name: 'Growth' }));
      const values = await screen.findAllByRole(
        'cell',
        { name: /^4(?:\.0+)?$/ },
        { timeout: 2500 }
      );
      expect(values).toHaveLength(2);
      expect(screen.getAllByRole('cell', { name: /^5(?:\.0+)?$/ })).toHaveLength(2);
    });

    it('shows saved columns when the selected metric is unavailable in the cohort', async () => {
      await renderView(
        <CompareView />,
        `runs=${RUN_A},${RUN_B}&metrics=ph&cols=product_concentration:max`
      );

      expect(await screen.findByText('No metrics selected.')).toBeVisible();
      expect(screen.getAllByRole('cell', { name: 'not plotted' })).toHaveLength(2);
    });

  it('offers recorded event kinds by run coverage and marks runs without a timed anchor', async () => {
    const user = fakeTimerUser();
    const first = {
      id: '11a11111-1111-4111-8111-111111111111',
      event_type: ' Temperature_Shift ',
      event_ts_utc: '2026-08-25T00:00:00Z',
      time_source: 'manual',
      created_at: '2026-08-25T00:00:00Z',
      created_by: null,
      description: null,
    };
    const untimed = {
      ...first,
      id: '11b11111-1111-4111-8111-111111111111',
      event_type: 'temperature_shift',
      event_ts_utc: null,
    };
    vi.mocked(runsAPI.compare).mockImplementation(async (body) => {
      const shifted = body.event_anchor === 'temperature_shift';
      const base = comparison(
        shifted ? [series(RUN_A, { times: [0, 12] })] : [series(RUN_A), series(RUN_B)]
      );
      return {
        ...base,
        request: { ...base.request, ...body },
        events: {
          [RUN_A]: [first, { ...first, id: 'later', event_ts_utc: '2026-08-25T12:00:00Z' }],
          [RUN_B]: [untimed],
        },
        ...(shifted && {
          event_alignment: {
            rule: 'earliest_timed_event' as const,
            anchors: [
              {
                run_id: RUN_A,
                event_type: 'temperature_shift',
                status: 'found' as const,
                event_id: first.id,
                event_ts_utc: first.event_ts_utc,
              },
              {
                run_id: RUN_B,
                event_type: 'temperature_shift',
                status: 'missing_timestamp' as const,
                event_id: untimed.id,
                event_ts_utc: null,
              },
            ],
          },
        }),
      };
    });
    const view = await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');

    await user.click(screen.getByTestId('alignment-select'));
    await user.click(
      await screen.findByRole('option', { name: 'Align to temperature shift · 2 runs, 1 timed' })
    );

    expect((await followUrl(view)).get('align')).toBe('event:temperature_shift');
    await waitFor(() => expect(screen.getByTestId('compare-window')).toHaveTextContent('0–12 h'));
    const run = within(screen.getByTestId('cohort-strip')).getByRole('button', {
      name: 'Highlight run_b in every chart',
    });
    expect(run).toHaveTextContent('No anchor');
    expect(run).toHaveAccessibleDescription('No anchor');
  });

  it('sorts on a numeric header, and says which way in aria-sort', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.compare).mockResolvedValue(
      comparison([series(RUN_A), series(RUN_B, { values: [1, 9] })])
    );
    await renderView(<CompareView />);
    const table = await screen.findByTestId('cohort-summary-table');
    const order = () =>
      within(table)
        .getAllByRole('row')
        .slice(1)
        .map((row) => within(row).getAllByRole('cell')[0].textContent);

    expect(order()).toEqual(['run_a', 'run_b']);
    const header = within(table).getByRole('columnheader', { name: /Product Concentration/ });
    expect(header).toHaveTextContent('Final Product Concentration (g/L)');
    expect(header).not.toHaveAttribute('aria-sort');

    await user.click(within(header).getByRole('button', { name: /Product Concentration/ }));

    expect(order()).toEqual(['run_b', 'run_a']);
    expect(header).toHaveAttribute('aria-sort', 'descending');

    await user.click(within(header).getByRole('button', { name: /Product Concentration/ }));

    expect(order()).toEqual(['run_a', 'run_b']);
    expect(header).toHaveAttribute('aria-sort', 'ascending');
  });

  it('reports retained counts and withholds summaries from reduced charts', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue(
      comparison([
        series(RUN_A, { original_point_count: 5214, downsampled: true }),
        series(RUN_B, { original_point_count: 5180, downsampled: true }),
      ])
    );
    await renderView(<CompareView />);
    const table = await screen.findByTestId('cohort-summary-table');

    expect(within(table).getByText('5,214')).toBeInTheDocument();
    expect(within(table).getByText('5,180')).toBeInTheDocument();
    expect(within(table).getAllByText('reduced chart · withheld')).toHaveLength(2);
    expect(within(table).queryByText('4')).not.toBeInTheDocument();
    expect(screen.getByTestId('metric-panel')).toHaveTextContent('4 of 10,394 points shown');
  });

  it('prints a summary column at one precision and drops the columns every run shares', async () => {
    const lastAt = (value: number): Partial<RunComparisonSeries> => ({
      observation_origins: [fixtureOrigin()],
      times: [48],
      timestamps: ['2026-08-20T00:00:00Z'],
      values: [value],
      qualities: ['good'],
      gap_after: [false],
    });
    const base = comparison([series(RUN_A, lastAt(28.8)), series(RUN_B, lastAt(29.97))]);
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...base,
      runs: [runSummary(RUN_A, 'run_a'), { ...runSummary(RUN_B, 'run_b'), duration_hours: 36.4 }],
    });
    await renderView(<CompareView />);
    const table = await screen.findByTestId('cohort-summary-table');
    const rows = () =>
      within(table)
        .getAllByRole('row')
        .slice(1)
        .map((row) =>
          within(row)
            .getAllByRole('cell')
            .map((cell) => cell.textContent)
        );

    await waitFor(() =>
      expect(rows()).toEqual([
        ['run_a', '48 h', '28.80'],
        ['run_b', '36 h', '29.97'],
      ])
    );
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((header) => header.textContent)
    ).toEqual(['Run', 'Duration', 'Final Product Concentration (g/L)']);
  });

  it('fades the right edge of the summary until it is scrolled to the end', async () => {
    const restore = (['scrollWidth', 'clientWidth'] as const).map((name) => {
      const descriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, name);
      Object.defineProperty(HTMLElement.prototype, name, {
        configurable: true,
        get: () => (name === 'scrollWidth' ? 900 : 600),
      });
      return () => {
        if (descriptor) Object.defineProperty(HTMLElement.prototype, name, descriptor);
      };
    });
    try {
      await renderView(<CompareView />);
      const table = await screen.findByTestId('cohort-summary-table');
      expect(within(table).getByTestId('cohort-summary-more')).toBeInTheDocument();

      const scroller = within(table).getByRole('table').parentElement as HTMLElement;
      scroller.scrollLeft = 300;
      act(() => {
        scroller.dispatchEvent(new Event('scroll'));
      });

      await waitFor(() =>
        expect(within(table).queryByTestId('cohort-summary-more')).not.toBeInTheDocument()
      );
    } finally {
      for (const undo of restore) undo();
    }
  });

  it.each([{ failed: [RUN_B] }, { failed: [RUN_B, RUN_C] }])(
    'reports failed runs $failed in the banner, legend and summary',
    async ({ failed }) => {
      const runIds = [RUN_A, ...failed];
      vi.mocked(runsAPI.compare).mockResolvedValue(comparison([series(RUN_A)], runIds));
      await renderView(<CompareView />, `runs=${runIds.join(',')}`);

      const banner = await screen.findByTestId('failed-run-banner');
      expect(banner).toHaveTextContent(
        `${failed.map((id) => `run_${id[0]}`).join(', ')} did not load.`
      );
      expect(banner).toHaveTextContent(`1 of ${runIds.length} runs are plotted`);
      expect(
        within(banner).getByRole('button', {
          name: failed.length === 1 ? 'Retry run' : 'Retry runs',
        })
      ).toBeEnabled();
      const chips = within(screen.getByTestId('cohort-strip')).getAllByTestId('cohort-chip');
      for (const id of failed) {
        expect(chips.find((chip) => chip.dataset.runId === id)).toHaveAttribute(
          'data-failed',
          'true'
        );
      }
      expect(
        within(screen.getByTestId('cohort-summary-table')).getAllByText('not loaded')
      ).toHaveLength(failed.length);
    }
  );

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
    });
    await renderView(<CompareView />);

    const note = await screen.findByTestId('compare-exclusion-missing_anchor');
    expect(note).toHaveTextContent('run_b has no timed inoculation event');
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
    });
    await renderView(<CompareView />);

    expect(
      await screen.findByTestId('compare-diagnostic-missing_absolute_timestamps')
    ).toBeInTheDocument();
  });

  it('sends every run a link names past the cap, rather than plotting a silent subset', async () => {
    const ids = Array.from(
      { length: 13 },
      (_, index) => `${index.toString(16)}0000000-0000-4000-8000-000000000000`
    );
    await renderView(<CompareView />, `runs=${ids.join(',')}`);

    await waitFor(() => expect(runsAPI.compare).toHaveBeenCalled());
    expect(vi.mocked(runsAPI.compare).mock.calls[0][0]).toMatchObject({ run_ids: ids });
  });

  it('offers one action and one sentence when nothing is picked', async () => {
    await renderView(<CompareView />, '');

    const empty = await screen.findByTestId('compare-empty-state');
    expect(empty).toHaveTextContent('Pick 2–12 runs to compare');
    expect(screen.getAllByRole('button', { name: /Add runs/ })).toHaveLength(1);
    expect(screen.queryByText('Metrics')).not.toBeInTheDocument();
    expect(screen.queryByText('Window')).not.toBeInTheDocument();
  });

  describe('reopening the last comparison', () => {
    // The shared setup stubs `localStorage` to store nothing; reopening reads what a past visit stored.
    const spies: { mockRestore: () => void }[] = [];
    beforeEach(() => {
      const store = new Map<string, string>();
      spies.push(
        vi
          .spyOn(window.localStorage, 'getItem')
          .mockImplementation((key) => store.get(key) ?? null),
        vi.spyOn(window.localStorage, 'setItem').mockImplementation((key, value) => {
          store.set(key, String(value));
        })
      );
    });
    afterEach(() => {
      for (const spy of spies.splice(0)) spy.mockRestore();
    });

    it('reopens the last comparison drawn when opened without runs', async () => {
      rememberCohort('principal:workspace', {
        runIds: [RUN_A, RUN_B],
        metrics: ['product_concentration'],
        preset: 'custom',
        alignment: 'inoculation',
        openedAt: 0,
        label: 'FP-MAB-411',
      });
      const { router } = await renderView(<CompareView />, '');

      await waitFor(() => expect(router.state.location.searchStr).not.toBe(''));
      const query = new URLSearchParams(router.state.location.searchStr);
      expect(query.get('runs')).toBe(`${RUN_A},${RUN_B}`);
      expect(query.get('metrics')).toBe('product_concentration');
      expect(router.history.length).toBe(1);
    });

    it('stays empty when the cohort is emptied on the page', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const { router } = await renderView(<CompareView />);
      await settleChart();
      await act(() => router.navigate({ href: '/analytics/compare', replace: true }));

      expect(await screen.findByTestId('compare-empty-state')).toBeInTheDocument();
      expect(screen.getByTestId('recent-cohort')).toBeInTheDocument();
      expect(router.state.location.href).toBe('/analytics/compare');
    });
  });

  it('applies a cohort from the sheet in one write, not one per checkbox', async () => {
    const user = userEvent.setup();
    const { router } = await renderView(<CompareView />, `runs=${RUN_A}`);
    await screen.findByTestId('cohort-strip');
    const writes: string[] = [];
    router.history.subscribe(({ location }) => {
      writes.push(location.href);
    });

    await user.click(screen.getByTestId('add-runs-button'));
    const sheet = await screen.findByTestId('add-runs-sheet');
    expect(sheet).toHaveClass('data-[side=right]:sm:max-w-[400px]');
    expect(sheet).not.toHaveClass('data-[side=right]:sm:max-w-sm');
    expect(sheet).not.toHaveClass('data-[side=right]:w-3/4');
    expect(sheet).toHaveAttribute('aria-describedby');
    expect(
      document.getElementById(sheet.getAttribute('aria-describedby') as string)
    ).not.toBeEmptyDOMElement();
    const rows = within(sheet).getAllByTestId('run-result-row');
    await user.click(rows[1]);
    await user.click(within(sheet).getByTestId('apply-cohort'));

    await waitFor(() => expect(writes).toHaveLength(1));
    expect(new URLSearchParams(router.state.location.searchStr).get('runs')).toBe(
      `${RUN_A},${RUN_B}`
    );
  });

  it('excludes a run whose stored unit is not the panel’s, and names it', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue(
      comparison([series(RUN_A), series(RUN_B, { unit: 'mg/L' })])
    );
    await renderView(<CompareView />);

    const panel = await screen.findByTestId('metric-panel');
    await waitFor(() => expect(panel).toHaveTextContent('1 of 2 runs'));
    expect(panel).toHaveTextContent('1 series excluded from this axis: run_b reports mg/L');
  });

  it('splits a run with a different stored unit into its own panel when asked', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.compare).mockResolvedValue(
      comparison([
        series(RUN_A),
        series(RUN_B, {
          unit: 'mg/L',
          descriptor: fixtureDescriptor(RUN_B, { unit_symbol: 'mg/L' }),
        }),
      ])
    );
    await renderView(<CompareView />);
    await screen.findByTestId('metric-panel');

    await user.click(screen.getByRole('radio', { name: 'Split panels' }));

    await waitFor(() => expect(screen.getAllByTestId('metric-panel')).toHaveLength(2));
    expect(screen.getByRole('radio', { name: 'Split panels' })).toHaveAttribute(
      'aria-checked',
      'true'
    );
  });

  it('offers Custom only once the plotted metrics match no preset, already selected', async () => {
    const base = comparison([series(RUN_A), series(RUN_B)]);
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...base,
      metrics: [
        ...base.metrics,
        {
          variable_name: 'glucose',
          variable_display_name: 'Glucose (g/L)',
          units: ['g/L'],
          measurement_category: 'process_variable',
          run_ids: [RUN_A, RUN_B],
        },
      ],
    });
    const { router } = await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    const presetNames = () =>
      within(screen.getByRole('radiogroup', { name: 'Metric preset' }))
        .getAllByRole('radio')
        .map((radio) => radio.textContent);
    expect(presetNames()).toEqual(['Growth', 'Metabolites', 'Process', 'Gases']);

    await act(() =>
      router.navigate({
        href: `/analytics/compare?runs=${RUN_A},${RUN_B}&metrics=product_concentration,glucose`,
      })
    );

    await waitFor(() => expect(presetNames()).toContain('Custom'));
    expect(screen.getByRole('radio', { name: 'Custom' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('radio', { name: 'Custom' })).toBeEnabled();
  });

  it('disables unavailable presets and leaves the current comparison in place', async () => {
    const { router } = await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    const metabolites = screen.getByRole('radio', { name: 'Metabolites' });

    expect(metabolites).toBeDisabled();
    expect(metabolites).toHaveAccessibleDescription('No metrics from this preset are available.');
    await userEvent.setup().click(metabolites);

    expect(new URLSearchParams(router.state.location.searchStr).get('preset')).toBeNull();
    expect(screen.getByTestId('metric-panel')).toHaveTextContent('Product Concentration');
  });

  it('plots methanol and glycerol when Metabolites is chosen for a microbial cohort', async () => {
    const measurements = [
      { code: 'agitation', name: 'Agitation', unit: 'rpm' },
      { code: 'glycerol_conc', name: 'Glycerol', unit: 'g/L' },
      { code: 'methanol_conc', name: 'Methanol', unit: 'g/L' },
    ];
    const runIds = [RUN_A, RUN_B];
    vi.mocked(runsAPI.compare).mockImplementation(async ({ metrics }) => {
      const selected = measurements.filter(({ code }) => !metrics || metrics.includes(code));
      return {
        ...comparison(
          selected.flatMap(({ code, name, unit }) =>
            runIds.map((id) =>
              series(id, {
                series_id: code,
                variable_name: code,
                variable_display_name: name,
                unit,
                descriptor: fixtureDescriptor(id, { unit_symbol: unit }),
              })
            )
          )
        ),
        metrics: selected.map(({ code, name, unit }) => ({
          variable_name: code,
          variable_display_name: name,
          units: [unit],
          measurement_category: 'process_variable',
          run_ids: runIds,
        })),
      };
    });
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    const metabolites = screen.getByRole('radio', { name: 'Metabolites' });

    expect(metabolites).toBeEnabled();
    await userEvent.setup().click(metabolites);

    await waitFor(() =>
      expect(
        screen.getAllByTestId('metric-panel').map((panel) => panel.getAttribute('data-metric'))
      ).toEqual(['Methanol', 'Glycerol'])
    );
    expect(metabolites).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('radio', { name: 'Growth' })).toBeDisabled();
  });

  it('leaves Add runs to the cohort strip once runs are picked', async () => {
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');

    const header = document.querySelector<HTMLElement>('[data-slot="page-header"]');
    expect(header).not.toBeNull();
    expect(within(header as HTMLElement).queryByRole('button', { name: /Add runs/ })).toBeNull();
    expect(
      within(screen.getByTestId('cohort-strip')).getByRole('button', { name: /Add runs/ })
    ).toBeEnabled();
  });

  it('groups both exports under one menu named for the file each writes', async () => {
    const user = userEvent.setup();
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');

    await user.click(screen.getByRole('button', { name: 'Export' }));

    expect((await screen.findAllByRole('menuitem')).map((item) => item.textContent)).toEqual([
      'CSV, one column per run and metric',
      'CSV, one row per reading',
    ]);
  });

  it('keeps the runs in the order they were picked', async () => {
    await renderView(<CompareView />, `runs=${RUN_B},${RUN_A}`);
    await screen.findByTestId('cohort-panel-grid');

    expect(
      screen.getAllByTestId('cohort-chip').map((chip) => chip.getAttribute('data-run-id'))
    ).toEqual([RUN_B, RUN_A]);
  });

  it('counts a panel’s runs only when it plots fewer than the cohort', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue(comparison([series(RUN_A)]));
    await renderView(<CompareView />);

    await screen.findByTestId('cohort-panel-grid');
    expect(screen.getByTestId('metric-panel')).toHaveTextContent('1 of 2 runs');
  });

  it.each([12, 13])('stops offering Add runs with %i runs and says why', async (count) => {
    const ids = Array.from(
      { length: count },
      (_, index) => `${index.toString(16)}0000000-0000-4000-8000-000000000000`
    );
    await renderView(<CompareView />, `runs=${ids.join(',')}`);

    const strip = await screen.findByTestId('cohort-strip');
    const add = within(strip).getByRole('button', { name: /Add runs/ });
    expect(add).toBeDisabled();
    expect(add).toHaveAccessibleDescription('Maximum 12 runs');
  });
});
