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
import { type RunComparisonResponse, runsAPI } from '@/lib/api/endpoints/runs';
import CompareView from '../compare-view';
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
      event_anchor: eventAnchor,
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
    body.event_anchor
      ? anchorMissing(body.event_anchor)
      : comparison([elapsedOnly(RUN_A), elapsedOnly(RUN_B)])
  );
});

describe('runs with elapsed hours only', () => {
  it('switches from an empty anchored view to elapsed time and plots both runs', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const { router } = await renderView(<CompareView />);

    const empty = await screen.findByTestId('comparison-empty-state');
    expect(empty).toHaveTextContent('Every point was dropped by the current view');
    expect(plottedRequests()[0]).toMatchObject({ event_anchor: 'inoculation' });
    charted.options = [];
    await user.click(within(empty).getByRole('button', { name: 'Use elapsed time' }));
    await act(async () => void (await vi.advanceTimersByTimeAsync(1000)));

    expect(new URLSearchParams(router.state.location.searchStr).get('align')).toBe('elapsed');
    await screen.findByTestId('cohort-panel-grid');
    const request = plottedRequests().at(-1);
    expect(request).toMatchObject({ alignment: 'relative' });
    expect(request).not.toHaveProperty('event_anchor');
    expect(screen.getByTestId('alignment-select')).toHaveTextContent('Elapsed time');
    await waitFor(() =>
      expect(plottedSeriesNames()).toEqual(expect.arrayContaining(['run_a', 'run_b']))
    );
  });

  it('opens elapsed time from the pre-redesign ?align=relative', async () => {
    await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&align=relative`);

    await screen.findByTestId('cohort-panel-grid');
    expect(plottedRequests()[0]).toMatchObject({ alignment: 'relative' });
    expect(plottedRequests()[0]).not.toHaveProperty('event_anchor');
    expect(screen.getByTestId('alignment-select')).toHaveTextContent('Elapsed time');
    expect(plottedSeriesNames()).toEqual(expect.arrayContaining(['run_a', 'run_b']));
  });
});
