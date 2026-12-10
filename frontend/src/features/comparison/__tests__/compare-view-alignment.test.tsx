import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

vi.mock(
  '@/lib/api/endpoints/runs',
  async () => (await import('./compare-view-fixtures')).mockCompareRuns
);
vi.mock(
  '@/lib/api/endpoints/metrics',
  async () => (await import('./compare-view-fixtures')).mockCompareMetrics
);
vi.mock(
  '@/providers/auth-provider',
  async () => (await import('./compare-view-fixtures')).mockCompareAuth
);
vi.mock(
  'echarts-for-react/lib/core',
  async () => (await import('./compare-view-fixtures')).mockCompareChart
);

import { runsAPI } from '@/lib/api/endpoints/runs';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import CompareView from '../compare-view';
import {
  comparison,
  fakeTimerUser,
  followUrl,
  mockTreatments,
  RUN_A,
  RUN_B,
  renderView,
  series,
  setupCompareView,
} from './compare-view-fixtures';

setupCompareView();

describe('CompareView event alignment', () => {
  it('disables By treatment when a treatment URL specifies clock time', async () => {
    const { search } = mockTreatments([1]);
    await renderView(<CompareView />, search.replace('align=elapsed', 'align=clock'));
    expect(screen.getByRole('radio', { name: 'By treatment' })).toBeDisabled();
    expect(screen.getByRole('radiogroup', { name: 'Lines' })).toHaveAccessibleDescription(
      'By treatment requires elapsed time or event alignment.'
    );
    expect(screen.getByRole('radio', { name: 'Per run' })).toBeChecked();
    await waitFor(() =>
      expect(runsAPI.compare).toHaveBeenCalledWith(
        expect.objectContaining({ group_by: 'run', alignment: 'absolute' }),
        expect.anything()
      )
    );
  });

  it('requests and displays the selected alignment, omitting the default from the URL', async () => {
    const user = fakeTimerUser();
    vi.mocked(runsAPI.compare).mockImplementation(async (body) => ({
      ...comparison(
        [RUN_A, RUN_B].map((runId) =>
          series(runId, {
            frame: 'anchor_relative',
            anchor_event_type: body.event_anchor_kind ?? null,
            times: series(runId).times.map(
              (hours) => hours - (body.event_anchor_kind === 'induction' ? 6 : 0)
            ),
          })
        )
      ),
      events: {
        [RUN_A]: ['inoculation', 'induction'].map((event_type) => ({
          id: event_type,
          event_type,
          event_kind: event_type,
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
    await user.click(await screen.findByRole('option', { name: /Induction or production start/ }));

    expect((await followUrl(view)).get('align')).toBe('induction');
    await waitFor(() =>
      expect(runsAPI.compare).toHaveBeenCalledWith(
        expect.objectContaining({ alignment: 'relative', event_anchor_kind: 'induction' }),
        expect.anything()
      )
    );
    await waitFor(() => expect(screen.getByTestId('compare-window')).toHaveTextContent('-6–18 h'));
    expect(screen.queryByRole('combobox', { name: 'Event occurrence' })).toBeNull();

    await user.click(screen.getByTestId('alignment-select'));
    await user.click(await screen.findByRole('option', { name: 'Automatic' }));

    expect((await followUrl(view)).has('align')).toBe(false);
    await waitFor(() => expect(screen.getByTestId('compare-window')).toHaveTextContent('0–24 h'));
  });

  it('offers recorded event kinds by run coverage and marks runs without a timed anchor', async () => {
    const user = fakeTimerUser();
    const first = {
      id: '11a11111-1111-4111-8111-111111111111',
      event_type: ' Temperature_Shift ',
      event_kind: 'temperature_shift',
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
      const shifted = body.event_anchor_kind === 'temperature_shift';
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
      await screen.findByRole('option', { name: 'Align to Temperature shift · 2 runs, 1 timed' })
    );

    expect((await followUrl(view)).get('align')).toBe('event:temperature_shift');
    await waitFor(() => expect(screen.getByTestId('compare-window')).toHaveTextContent('0–12 h'));
    const run = within(screen.getByTestId('cohort-strip')).getByRole('button', {
      name: 'Highlight run_b in every chart',
    });
    expect(run).toHaveTextContent('No anchor');
    expect(run).toHaveAccessibleDescription('No anchor');
  });

  it('offers an occurrence for a repeated kind and labels the resulting chart', async () => {
    const user = fakeTimerUser();
    const feed = {
      id: 'feed-1',
      event_type: 'Addition A',
      event_kind: 'feed',
      event_ts_utc: '2026-08-18T00:00:00Z',
      time_source: 'manual',
      created_at: '2026-08-18T00:00:00Z',
      created_by: null,
      description: null,
    };
    vi.mocked(runsAPI.compare).mockImplementation(async (body) => {
      const separation = body.occurrence === 'second' ? 3 : 0;
      const anchor = body.event_anchor_kind === 'feed';
      const descriptor = fixtureDescriptor(RUN_A);
      const response = comparison([
        series(RUN_A, {
          ...(anchor && {
            times: [-separation, 24 - separation],
            frame: 'anchor_relative',
            anchor_event_type: 'feed',
            descriptor: {
              ...descriptor,
              view: { ...descriptor.view, frame: 'anchor_relative', anchor_event_type: 'feed' },
            },
          }),
        }),
      ]);
      return {
        ...response,
        events: { [RUN_A]: [feed, { ...feed, id: 'feed-2', event_type: 'Addition B' }] },
        event_alignment: anchor
          ? {
              rule: 'event_kind_occurrence',
              event_kind: 'feed',
              occurrence: body.occurrence ?? 'first',
              label: separation ? 'Second feed' : 'First feed',
              anchors: [],
            }
          : null,
      };
    });
    const view = await renderView(<CompareView />);
    await screen.findByTestId('cohort-panel-grid');
    expect(screen.queryByRole('combobox', { name: 'Event occurrence' })).toBeNull();
    await user.click(screen.getByTestId('alignment-select'));
    await user.click(await screen.findByRole('option', { name: /Align to Feed/ }));
    await user.click(await screen.findByRole('combobox', { name: 'Event occurrence' }));
    await user.click(await screen.findByRole('option', { name: 'Second' }));
    expect((await followUrl(view)).get('occurrence')).toBe('second');
    await waitFor(() => {
      expect(runsAPI.compare).toHaveBeenLastCalledWith(
        expect.objectContaining({ event_anchor_kind: 'feed', occurrence: 'second' }),
        expect.anything()
      );
      expect(screen.getByTestId('compare-window')).toHaveTextContent('-3–21 h');
      expect(screen.getByRole('img', { name: /Hours from Second feed/i })).toBeVisible();
    });
  });

  it('explains an excluded run in the axis note instead of calling it failed', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...comparison([series(RUN_A)]),
      event_alignment: {
        rule: 'event_kind_occurrence',
        event_kind: 'inoculation',
        label: 'Inoculation',
        anchors: [],
      },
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
});

describe('Compare treatment controls', () => {
  it('offers treatment exports and changes the spread in the panel table', async () => {
    const user = userEvent.setup();
    const { grouped, search } = mockTreatments([3]);
    const [line] = grouped.treatment_series ?? [];
    line.sd[0] = 0.4;
    line.min[0] = 3.7;
    line.max[0] = 4.5;
    grouped.t_quantiles = { 3: 4.30265272975 };
    const view = await renderView(
      <CompareView />,
      `${search}&band=ci&cols=product_concentration:at_t:8`
    );
    await screen.findByTestId('cohort-panel-grid');
    expect(runsAPI.compare).toHaveBeenLastCalledWith(
      expect.objectContaining({
        group_by: 'treatment',
        at_times: [{ metric_code: 'product_concentration', requested_hours: 8 }],
      }),
      expect.anything()
    );
    expect(screen.getByRole('button', { name: 'Copy link' })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: /^Export$/ }));
    expect(screen.getByRole('menuitem', { name: 'CSV, treatment readings' })).toBeEnabled();
    expect(screen.getByRole('menuitem', { name: 'CSV, treatment summary' })).toBeEnabled();
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('radio', { name: 'Range' }));
    await waitFor(() =>
      expect(new URLSearchParams(view.router.state.location.searchStr).get('band')).toBe('range')
    );

    await user.click(screen.getByRole('button', { name: 'Product Concentration panel menu' }));
    const menu = within(await screen.findByRole('menu'));
    expect(menu.getByRole('menuitem', { name: 'Export PNG' })).toBeEnabled();
    expect(menu.getByRole('menuitem', { name: 'Export CSV, 1 treatment' })).toBeEnabled();
    await user.click(menu.getByRole('menuitem', { name: 'View as table' }));
    const table = await screen.findByRole('dialog');
    expect(table).toHaveAccessibleDescription(/interpolated linearly.*4 × their median interval/);
    expect(
      within(table).getByRole('row', { name: /Setpoint 1.*3.*4.1.*3.70 to 4.50 · range/ })
    ).toBeVisible();
  });
});
