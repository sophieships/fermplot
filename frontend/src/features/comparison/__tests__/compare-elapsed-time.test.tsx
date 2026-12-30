import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub } from '@/__tests__/fetch-stub';
import { comparisonRequestFixture } from '@/__tests__/fixtures/run';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import CompareView from '../compare-view';
import { assaySeries } from './compare-assay-fixtures';
import {
  charted,
  compared,
  comparison,
  plottedRequests,
  RUN_A,
  RUN_B,
  renderView,
  series,
  serveCompare,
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

function elapsedOnly(runId: string) {
  return series(runId, { timestamps: [null, null], frame: 'run_relative' });
}

function anchorMissing(eventAnchor: string): RunComparisonResponse {
  return {
    ...comparison([]),
    request: comparisonRequestFixture({
      run_ids: [RUN_A, RUN_B],
      alignment: 'relative',
      event_anchor_kind: eventAnchor,
      max_points_per_series: 2000,
    }),
    missing_series: [RUN_A, RUN_B].map((runId) => ({
      descriptor: null,
      run_id: runId,
      variable_name: 'product_concentration',
      reason: 'missing_anchor' as const,
    })),
    warnings: [RUN_A, RUN_B].map((runId) => ({
      code: 'missing_anchor' as const,
      message: `Run '${runId}' is missing event anchor '${eventAnchor}'.`,
      detail: { run_id: runId, event_anchor: eventAnchor },
    })),
  };
}

function plottedSeriesNames() {
  return [...charted.options, ...charted.patches].flatMap((option) =>
    ((option as { series?: { name?: string }[] }).series ?? []).map((entry) => entry.name)
  );
}

beforeEach(() => {
  serveCompare(api, (body) =>
    body.event_anchor_kind
      ? anchorMissing(body.event_anchor_kind)
      : comparison([elapsedOnly(RUN_A), elapsedOnly(RUN_B)])
  );
});

describe('runs with elapsed hours only', () => {
  it('switches from an empty anchored view to elapsed time and plots both runs', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const { router } = await renderView(
      <CompareView />,
      `runs=${RUN_A},${RUN_B}&align=inoculation`
    );

    const empty = await screen.findByTestId('comparison-empty-state');
    expect(empty).toHaveTextContent('Every point was dropped by the current view');
    expect(plottedRequests(api)[0]).toMatchObject({ event_anchor_kind: 'inoculation' });
    charted.options = [];
    charted.patches = [];
    await user.click(within(empty).getByRole('button', { name: 'Use elapsed time' }));
    await act(async () => void (await vi.advanceTimersByTimeAsync(1000)));

    expect(new URLSearchParams(router.state.location.searchStr).get('align')).toBe('elapsed');
    await screen.findByTestId('cohort-panel-grid');
    const request = plottedRequests(api).at(-1);
    expect(request).toMatchObject({ alignment: 'relative' });
    expect(request?.event_anchor_kind).toBeNull();
    expect(screen.getByTestId('alignment-select')).toHaveTextContent('Elapsed time');
    await waitFor(() =>
      expect(plottedSeriesNames()).toEqual(expect.arrayContaining(['run_a', 'run_b']))
    );
  });

  it('adds an at-time column for a plotted assay and keeps its fractional hour in the URL', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const base = comparison([], [RUN_A, RUN_B]);
    serveCompare(api, (request) => ({
      ...base,
      assay_series: [
        assaySeries(RUN_A, {
          variable_name: 'glucose',
          variable_display_name: 'Glucose',
        }),
      ],
      metrics: [
        {
          variable_name: 'glucose',
          variable_display_name: 'Glucose',
          measurement_category: null,
          units: ['g/L'],
          run_ids: [RUN_A],
        },
      ],
      at_time_results: request.at_times?.map((column) => ({
        ...column,
        run_id: RUN_A,
        series_count: 1,
        acquisition_id: '00000000-0000-0000-0000-000000000001',
        value: 2,
        unit: 'g/L',
        observation_hours: 14.2,
        distance_hours: 4,
        tie_count: 1,
        reason: null,
      })),
    }));
    const view = await renderView(
      <CompareView />,
      `runs=${RUN_A},${RUN_B}&align=elapsed&metrics=glucose`
    );
    const summary = await screen.findByRole('region', { name: 'Cohort summary' });
    await user.click(within(summary).getByRole('button', { name: 'Add column' }));
    const picker = within(screen.getByRole('dialog'));
    await user.click(picker.getByRole('button', { name: /Glucose/ }));
    expect(picker.getByRole('button', { name: /^final$/i })).toBeVisible();
    const input = picker.getByRole('spinbutton', { name: 'Elapsed hours' });
    await user.clear(input);
    await user.type(input, '10.2');
    await user.click(picker.getByRole('button', { name: 'Add' }));

    await act(async () => void (await vi.advanceTimersByTimeAsync(1000)));
    expect(new URLSearchParams(view.router.state.location.searchStr).get('cols')).toBe(
      'glucose:last,glucose:at_t:10.2'
    );
    expect(screen.getByText('Nearest 14.20 h')).toBeVisible();
    expect(screen.getByRole('columnheader', { name: /Glucose at 10\.2 h/ })).toBeVisible();
    expect(compared(api).at(-1)).toEqual(
      expect.objectContaining({ at_times: [{ metric_code: 'glucose', requested_hours: 10.2 }] })
    );
  });

  it('opens elapsed time from the pre-redesign ?align=relative', async () => {
    await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&align=relative`);

    await screen.findByTestId('cohort-panel-grid');
    expect(plottedRequests(api)[0]).toMatchObject({ alignment: 'relative' });
    expect(plottedRequests(api)[0].event_anchor_kind).toBeNull();
    expect(screen.getByTestId('alignment-select')).toHaveTextContent('Elapsed time');
    expect(plottedSeriesNames()).toEqual(expect.arrayContaining(['run_a', 'run_b']));
  });
});
