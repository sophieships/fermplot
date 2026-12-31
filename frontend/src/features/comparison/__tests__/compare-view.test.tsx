import { focusManager } from '@tanstack/react-query';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, refusal } from '@/__tests__/fetch-stub';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { renderWithProviders } from '@/__tests__/test-utils';
import { makeQueryClient } from '@/lib/query-client';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import CompareView from '../compare-view';
import { rememberCohort } from '../lib/recent-cohorts';
import {
  COMPARE,
  charted,
  compared,
  comparison,
  fakeTimerUser,
  followUrl,
  plottedRequests,
  RUN_A,
  RUN_B,
  renderView,
  series,
  serveCompare,
  settleChart,
  stubCompareApi,
} from './compare-view-fixtures';

vi.mock(
  'echarts-for-react/lib/core',
  async () => (await import('./compare-view-fixtures')).mockCompareChart
);

let api: ApiFetchStub;

beforeEach(() => {
  api = stubCompareApi();
});

const RUN_C = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
const PIN_WARNING = /shared comparison is out of date/;
const PINNED_SEARCH = `runs=${RUN_A},${RUN_B}&metrics=product_concentration&snapshot=${encodeURIComponent(
  JSON.stringify({
    series_representation: 'acquisition-v2',
    input_revisions: [RUN_A, RUN_B].map((run_id) => ({ run_id, data_revision: '7' })),
    catalog_fingerprint: 'a'.repeat(64),
    fingerprint: 'b'.repeat(64),
  })
)}`;

function servePinnedConflict() {
  serveCompare(api, (body) =>
    body.expected_revisions?.[0].expected_data_revision === '7'
      ? refusal(409, { code: 'comparison_revision_mismatch' })
      : comparison([series(RUN_A), series(RUN_B)])
  );
}

describe('CompareView', () => {
  it('shows a failed recomputation beside the prior value until removal and refocus', async () => {
    const user = userEvent.setup();
    api.on('get', /\/quantities$/, []);
    api.on('get', new RegExp(RUN_A + '/quantities$'), [
      {
        id: 'qty',
        name: 'Harvest check',
        state: 'failed',
        failure: 'storage_refused',
        published: {
          stale_reasons: ['run_changed'],
          value: {
            spec: {
              calculation: { method: 'last:v1' },
              output: { dimensionless: false },
              selection: { quality: ['good'] },
            },
            metric: 'Product',
            unit: 'g/L',
            window: { kind: 'all' },
            doubling_time_hours: null,
            resolver_exclusions: {},
            result: {
              outcome: 'value',
              value: 8.2,
              reason: null,
              accounting: { included: 3, missing_value: 1 },
              origin_ids: [],
            },
          },
        },
      },
    ]);
    await renderWithProviders(<CompareView />, {
      url: `/analytics/compare?runs=${RUN_A},${RUN_B}`,
      queryClient: makeQueryClient(),
    });
    await user.click(await screen.findByText('Declared run quantities'));
    expect(await screen.findByText('Harvest check')).toBeVisible();
    expect(screen.getByText(/storage allowance left for results/)).toBeVisible();
    expect(screen.getByText(/Stale.*run data changed/)).toBeVisible();
    expect(screen.getByText('8.2 g/L')).toBeVisible();
    expect(screen.getByText(/3 readings · 1 skipped/)).toBeVisible();
    api.on('get', /\/quantities$/, []);
    try {
      await act(async () => focusManager.setFocused(true));
      await waitFor(() => expect(screen.queryByText('Harvest check')).not.toBeInTheDocument());
    } finally {
      focusManager.setFocused(undefined);
    }
  });

  it('offers a viewer no way to save the comparison as an artifact', async () => {
    await renderView(<CompareView />, undefined, 'viewer');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Copy link' })).toBeEnabled());
    expect(screen.queryByRole('button', { name: 'Save as artifact' })).not.toBeInTheDocument();
  });

  it('hides saving for a technician when the workspace only supports artifact reads', async () => {
    api.on('get', '/api/capabilities', sessionCapabilities({ workspaceId: 'w' }));
    const { queryClient } = await renderView(<CompareView />, undefined, 'technician');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Copy link' })).toBeEnabled());
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));
    expect(screen.queryByRole('button', { name: 'Save as artifact' })).not.toBeInTheDocument();
  });

  it('offers a technician to save the comparison as an artifact', async () => {
    await renderView(<CompareView />, undefined, 'technician');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Copy link' })).toBeEnabled());
    expect(screen.getByRole('button', { name: 'Save as artifact' })).toBeEnabled();
  });

  it('shows a metrics failure and retries the catalog request', async () => {
    api.on('post', COMPARE, refusal(503, 'metrics unavailable'));
    await renderView(<CompareView />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('metrics unavailable');
    const before = compared(api).length;
    await userEvent.setup().click(within(alert).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(compared(api).length).toBeGreaterThan(before));
  });

  it('refetches the diagnostic quality set and explains exclusions', async () => {
    const user = fakeTimerUser();
    api.on('post', COMPARE, {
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
      expect(compared(api)).toContainEqual(
        expect.objectContaining({ quality: ['good', 'suspect', 'bad'] })
      )
    );
    expect(screen.getByText(/Diagnostic mode includes invalidated data/)).toBeInTheDocument();
  });

  it('reserves the panels the catalog resolved to, not a fixed four', async () => {
    serveCompare(api, (body) =>
      body.max_points_per_series === 10
        ? comparison([series(RUN_A), series(RUN_B)])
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

  it('opens the cohort grid with its legend and automatic alignment', async () => {
    await renderView(<CompareView />);

    await screen.findByTestId('cohort-panel-grid');
    expect(screen.getAllByTestId('metric-panel')).toHaveLength(1);
    expect(screen.getAllByTestId('cohort-chip')).toHaveLength(2);
    expect(screen.getByTestId('cohort-strip')).toHaveTextContent('2 of 12 runs');
    expect(screen.getByTestId('alignment-select')).toHaveTextContent('Automatic');
    expect(compared(api).at(-1)?.event_anchor_kind).toBeUndefined();
  });

  it('rereads the inputs on window focus without raising a banner', async () => {
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    const before = compared(api).length;

    await act(async () => window.dispatchEvent(new Event('focus')));

    await waitFor(() => expect(compared(api).length).toBeGreaterThan(before));
    expect(screen.getByTestId('cohort-panel-grid')).toBeInTheDocument();
    expect(screen.queryByText(/out of date/i)).not.toBeInTheDocument();
  });

  it('keeps the conflict on a pinned link through window focus until Retry is clicked', async () => {
    servePinnedConflict();
    await renderView(<CompareView />, PINNED_SEARCH);
    await screen.findByText(PIN_WARNING);
    const before = plottedRequests(api).length;

    await act(async () => {
      window.dispatchEvent(new Event('focus'));
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(plottedRequests(api)).toHaveLength(before);
    expect(screen.getByText(PIN_WARNING)).toBeInTheDocument();
    expect(screen.queryByTestId('cohort-panel-grid')).not.toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByTestId('cohort-panel-grid');
    expect(screen.queryByText(PIN_WARNING)).not.toBeInTheDocument();
  });

  describe('reconnecting with an expired metric list that lost the plotted metric', () => {
    const metricLists = () => compared(api).filter((body) => body.max_points_per_series === 10);

    async function openPinnedLink() {
      await renderWithProviders(<CompareView />, {
        url: `/analytics/compare?${PINNED_SEARCH}`,
        queryClient: makeQueryClient(),
      });
    }

    function loseMetric() {
      const respond = comparison([series(RUN_A), series(RUN_B)]);
      serveCompare(api, (body) =>
        body.max_points_per_series === 10 ? { ...respond, metrics: [] } : respond
      );
    }

    async function reconnectAfterExpiry() {
      vi.setSystemTime(Date.now() + 6 * 60 * 1000);
      await act(async () => {
        window.dispatchEvent(new Event('offline'));
        window.dispatchEvent(new Event('online'));
        await new Promise((resolve) => setTimeout(resolve, 20));
      });
    }

    beforeEach(() => {
      vi.useFakeTimers({ toFake: ['Date'] });
    });

    it('keeps the pinned conflict, and rereads the list again after Retry', async () => {
      servePinnedConflict();
      await openPinnedLink();
      await screen.findByText(PIN_WARNING);
      loseMetric();

      await reconnectAfterExpiry();
      expect(screen.getByText(PIN_WARNING)).toBeInTheDocument();
      expect(metricLists()).toHaveLength(1);

      await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
      await screen.findByTestId('cohort-panel-grid');

      await reconnectAfterExpiry();
      await waitFor(() => expect(metricLists()).toHaveLength(2));
      await waitFor(() =>
        expect(screen.queryByTestId('cohort-panel-grid')).not.toBeInTheDocument()
      );
    });

    it('keeps the loaded pinned chart', async () => {
      await openPinnedLink();
      await screen.findByTestId('cohort-panel-grid');
      loseMetric();

      await reconnectAfterExpiry();
      expect(screen.getByTestId('cohort-panel-grid')).toBeInTheDocument();
      expect(metricLists()).toHaveLength(1);
    });
  });

  it('keeps the chart and offers a retry when rereading the inputs fails', async () => {
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    api.on('post', COMPARE, refusal(503, 'Network unreachable'));

    await act(async () => window.dispatchEvent(new Event('focus')));

    const notice = await screen.findByTestId('comparison-refresh-error');
    expect(notice).toHaveTextContent('Network unreachable');
    expect(within(notice).getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.getByTestId('cohort-panel-grid')).toBeInTheDocument();
  });

  it('keeps the chart and offers a retry when refreshing the metric list fails', async () => {
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    serveCompare(api, (body) =>
      body.max_points_per_series === 10
        ? refusal(503, 'metrics unavailable')
        : comparison([series(RUN_A), series(RUN_B)])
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
      serveCompare(api, (body) =>
        comparison(
          body.run_ids.map((id) => series(id)),
          body.run_ids
        )
      );
      await renderView(<CompareView />, `runs=${RUN_A},${RUN_B},${RUN_C},${RUN_D}`);
      await waitFor(() => expect(plottedRequests(api)).toHaveLength(1));
      await screen.findByTestId('cohort-panel-grid');

      await user.click(screen.getByRole('button', { name: 'Remove run_a from the cohort' }));
      await act(async () => {
        vi.advanceTimersByTime(400);
      });
      await user.click(screen.getByRole('button', { name: 'Remove run_b from the cohort' }));
      await act(async () => {
        vi.advanceTimersByTime(2000);
      });

      await waitFor(() => expect(plottedRequests(api)).toHaveLength(2));
      expect(plottedRequests(api)[1]).toMatchObject({ run_ids: [RUN_C, RUN_D] });
    } finally {
      vi.useRealTimers();
    }
  });

  it('lists the plotted metrics and the window as terms', async () => {
    await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');

    const terms = screen.getAllByRole('term').map((term) => term.textContent);
    expect(terms).toEqual(['Metrics', 'Window']);
    const window = screen.getByTestId('compare-window');
    expect(window).toHaveRole('definition');
    expect(window).toHaveTextContent('0–24 h');
  });

  it('still reports timestampless points when no series was excluded for them', async () => {
    api.on('post', COMPARE, {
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

  it.each(['', '&group=treatment&align=clock'])(
    'names the per-run limit for an oversized link (%s)',
    async (suffix) => {
      const ids = Array.from(
        { length: 13 },
        (_, index) => `${index.toString(16)}0000000-0000-4000-8000-000000000000`
      );
      await renderView(<CompareView />, `runs=${ids.join(',')}${suffix}`);

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'Per run and Clock time accept up to 12 runs.'
      );
      expect(compared(api)).toEqual([]);
    }
  );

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
      rememberCohort('person:workspace', {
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
    expect(sheet).toHaveAttribute('aria-describedby');
    expect(
      document.getElementById(sheet.getAttribute('aria-describedby') as string)
    ).not.toBeEmptyDOMElement();
    const rows = await within(sheet).findAllByTestId('run-result-row');
    await user.click(rows[1]);
    await user.click(within(sheet).getByTestId('apply-cohort'));

    await waitFor(() => expect(writes).toHaveLength(1));
    expect(new URLSearchParams(router.state.location.searchStr).get('runs')).toBe(
      `${RUN_A},${RUN_B}`
    );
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
