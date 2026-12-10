import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  comparisonRequestFixture,
  emptyRunFacets,
  runDetailFixture,
} from '@/__tests__/fixtures/run';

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

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    isWorkspaceReady: true,
    principal: null,
  }),
}));

// happy-dom cannot paint a canvas, so the options handed to ECharts are what gets asserted.
const charted = vi.hoisted(() => ({ options: [] as unknown[] }));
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
          setOption: (patch: unknown) => charted.options.push(patch),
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
import {
  type RunComparisonResponse,
  type RunComparisonSeries,
  runsAPI,
} from '@/lib/api/endpoints/runs';
import { fixtureOrigin } from '@/lib/validation/__tests__/series-fixtures';
import CompareView from '../compare-view';
import { assaySeries } from './compare-assay-fixtures';
import { comparison, RUN_A, RUN_B, renderView, runSummary, series } from './compare-view-fixtures';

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

function plottedRequests() {
  return vi
    .mocked(runsAPI.compare)
    .mock.calls.map(([body]) => body)
    .filter((body) => body.max_points_per_series === undefined);
}

function plottedSeriesNames() {
  return charted.options.flatMap((option) =>
    ((option as { series?: { name?: string }[] }).series ?? []).map((entry) => entry.name)
  );
}

// Radix Select needs pointer capture and scrollIntoView, which happy-dom lacks.
beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => undefined;
  Element.prototype.releasePointerCapture = () => undefined;
  Element.prototype.scrollIntoView = () => undefined;
});

afterEach(() => {
  vi.useRealTimers();
});

beforeEach(() => {
  vi.clearAllMocks();
  charted.options = [];
  window.localStorage.clear();
  vi.mocked(runsAPI.get).mockImplementation(async (runId) =>
    runDetailFixture({ id: runId, data_revision: '0', catalog_fingerprint: 'a'.repeat(64) })
  );
  vi.mocked(runsAPI.list).mockImplementation(async (params) => {
    const ids = params?.ids ?? [RUN_A, RUN_B];
    return {
      runs: ids.map((id) => ({ ...runSummary(id, `run_${id[0]}`), data_revision: '0' })),
      total: ids.length,
      limit: 50,
      offset: 0,
    };
  });
  vi.mocked(runsAPI.facets).mockResolvedValue({ total: 2, facets: emptyRunFacets });
  vi.mocked(runsAPI.getEvents).mockResolvedValue({ run_id: RUN_A, events: [], total: 0 });
  vi.mocked(metricsAPI.list).mockResolvedValue({
    metrics: [{ code: 'product_concentration', measurement_category: 'process_variable' }],
    total: 1,
  } as never);
  vi.mocked(runsAPI.compare).mockImplementation(async (body) =>
    body.event_anchor_kind
      ? anchorMissing(body.event_anchor_kind)
      : comparison([elapsedOnly(RUN_A), elapsedOnly(RUN_B)])
  );
});

describe('runs with elapsed hours only', () => {
  it.each([
    {
      scenario: 'two clocks from one delimited file',
      sourceNames: ['runs.csv', 'runs.csv'],
      labels: ['runs.csv · run_a', 'runs.csv · run_b'],
    },
    {
      scenario: 'two clocks without uploaded files',
      sourceNames: [undefined, undefined],
      labels: ['uploaded file · run_a', 'uploaded file · run_b'],
    },
    {
      scenario: 'two clocks with distinct worksheet names',
      sourceNames: ['ambr.xlsx · D-161646 pH 4 (1)', 'ambr.xlsx · D-161646 pH 4 (2)'],
      labels: ['ambr.xlsx · D-161646 pH 4 (1)', 'ambr.xlsx · D-161646 pH 4 (2)'],
    },
    {
      scenario: 'two clocks with the same source and run names',
      sourceNames: ['runs.csv', 'runs.csv'],
      labels: ['runs.csv · Replicate', 'runs.csv · Replicate · clock 2'],
      sharedRunName: 'Replicate',
    },
  ])(
    'names $scenario separately in Overlay',
    async ({ sourceNames, labels: [first, second], sharedRunName }) => {
      const sourceIds = [
        '11111111-1111-4111-8111-111111111111',
        '22222222-2222-4222-8222-222222222222',
      ];
      const entries = [RUN_A, RUN_B].map((runId, index): RunComparisonSeries => {
        const entry = elapsedOnly(runId);
        const sourceId = sourceIds[index];
        const id = `33333333-3333-4333-8333-33333333333${index}`;
        return {
          ...entry,
          source_display_name: sourceNames[index],
          series_id: `product_concentration-${index}`,
          acquisition_id: id,
          descriptor: {
            ...entry.descriptor,
            acquisition: {
              ...entry.descriptor.acquisition,
              id,
              native_origin: {
                schema_version: 1,
                kind: 'source_relative',
                data_source_id: sourceId,
              },
            },
            view: { ...entry.descriptor.view, run_origin_ts_utc: null, run_origin_kind: null },
          },
          observation_origins: [0, 1].map((row) => ({
            ...fixtureOrigin(row),
            data_source_id: sourceId,
          })),
        };
      });
      const result = comparison(entries);
      if (sharedRunName) result.runs = result.runs.map((run) => ({ ...run, name: sharedRunName }));
      vi.mocked(runsAPI.compare).mockResolvedValue(result);

      await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&align=elapsed&view=overlay`);

      const overlay = await screen.findByTestId('compare-overlay');
      const picker = within(overlay).getByRole('toolbar', { name: 'Overlay 2 metrics at most' });
      expect(picker).toHaveAccessibleDescription(
        `Product Concentration (g/L) is plotted against Source-relative hours (${second}), not Source-relative hours (${first}), so it stays in Grid view.`
      );
    }
  );

  it('switches from an empty anchored view to elapsed time and plots both runs', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const { router } = await renderView(
      <CompareView />,
      `runs=${RUN_A},${RUN_B}&align=inoculation`
    );

    const empty = await screen.findByTestId('comparison-empty-state');
    expect(empty).toHaveTextContent('Every point was dropped by the current view');
    expect(plottedRequests()[0]).toMatchObject({ event_anchor_kind: 'inoculation' });
    charted.options = [];
    await user.click(within(empty).getByRole('button', { name: 'Use elapsed time' }));
    await act(async () => void (await vi.advanceTimersByTimeAsync(1000)));

    expect(new URLSearchParams(router.state.location.searchStr).get('align')).toBe('elapsed');
    await screen.findByTestId('cohort-panel-grid');
    const request = plottedRequests().at(-1);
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
    vi.mocked(runsAPI.compare).mockImplementation(async (request) => ({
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
    expect(runsAPI.compare).toHaveBeenLastCalledWith(
      expect.objectContaining({ at_times: [{ metric_code: 'glucose', requested_hours: 10.2 }] }),
      expect.objectContaining({ signal: expect.any(AbortSignal) })
    );
  });

  it('opens elapsed time from the pre-redesign ?align=relative', async () => {
    await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&align=relative`);

    await screen.findByTestId('cohort-panel-grid');
    expect(plottedRequests()[0]).toMatchObject({ alignment: 'relative' });
    expect(plottedRequests()[0].event_anchor_kind).toBeNull();
    expect(screen.getByTestId('alignment-select')).toHaveTextContent('Elapsed time');
    expect(plottedSeriesNames()).toEqual(expect.arrayContaining(['run_a', 'run_b']));
  });
});
