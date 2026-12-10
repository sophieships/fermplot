import { QueryClientProvider } from '@tanstack/react-query';
import { act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { type ReactElement, type ReactNode, useLayoutEffect } from 'react';
import { afterEach, beforeAll, beforeEach, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import {
  comparisonRequestFixture,
  emptyRunFacets,
  runDetailFixture,
  runListItemFixture,
} from '@/__tests__/fixtures/run';
import { createTestQueryClient } from '@/__tests__/query-client';
import { ThemeProvider } from '@/components/theme-provider';
import type { metricsAPI } from '@/lib/api/endpoints/metrics';
import type {
  RunComparisonResponse,
  RunComparisonSeries,
  RunListItem,
  runsAPI,
} from '@/lib/api/endpoints/runs';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';

export const RUN_A = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
export const RUN_B = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

export function runSummary(id: string, name: string): RunListItem {
  return runListItemFixture({
    id,
    name,
    status: 'completed',
    created_at: '2026-08-18T00:00:00Z',
    run_start_ts_utc: '2026-08-18T00:00:00Z',
    duration_hours: 48,
    program: 'FP-MAB-411',
    site: 'Singapore MSAT',
  });
}

export function series(
  runId: string,
  overrides: Partial<RunComparisonSeries> = {}
): RunComparisonSeries {
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(runId, { unit_symbol: 'g/L' }),
    series_id: 'product_concentration',
    run_id: runId,
    variable_name: 'product_concentration',
    variable_display_name: 'Product Concentration (g/L)',
    unit: 'g/L',
    observation_origins: [fixtureOrigin(), fixtureOrigin()],
    times: [0, 24],
    source_time_hours: [0, 24],
    timestamps: ['2026-08-18T00:00:00Z', '2026-08-19T00:00:00Z'],
    values: [1, 4],
    qualities: ['good', 'good'],
    summary: { last: 4, min: 1, max: 4, mean: 2.5, last_tie_count: 1 },
    original_point_count: 2,
    downsampled: false,
    median_interval_hours: 24,
    gap_after: [false, false],
    frame: 'run_relative',
    anchor_event_type: null,
    ...overrides,
  };
}

export function comparison(
  entries: RunComparisonSeries[],
  runIds: string[] = [RUN_A, RUN_B]
): RunComparisonResponse {
  return {
    eligibility_exclusions: [],
    series_representation: 'acquisition-v2' as const,
    input_revisions: runIds.map((runId) => ({ run_id: runId, data_revision: '0' })),
    catalog_fingerprint: 'a'.repeat(64),
    fingerprint: 'b'.repeat(64),
    request: comparisonRequestFixture({
      run_ids: runIds,
      alignment: 'relative',
      max_points_per_series: 2000,
    }),
    events: {},
    event_alignment: null,
    quality_filter: ['good', 'suspect'],
    alignment: { mode: 'relative', x_field: 'times', sparse: true, interpolation: 'none' },
    runs: runIds.map((id) => runSummary(id, `run_${id[0]}`)),
    metrics: [
      {
        variable_name: 'product_concentration',
        variable_display_name: 'Product Concentration (g/L)',
        units: ['g/L'],
        measurement_category: 'process_variable',
        run_ids: runIds,
      },
    ],
    series: entries,
    missing_series: [],
    quality_exclusions: [],
    warnings: [],
  };
}

export async function renderView(ui: ReactElement, search = `runs=${RUN_A},${RUN_B}`) {
  const { renderAt } = await import('@/__tests__/memory-router');
  const client = createTestQueryClient();
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={client}>
        <ThemeProvider defaultTheme="light">{children}</ThemeProvider>
      </QueryClientProvider>
    );
  }
  return renderAt(search ? `/analytics/compare?${search}` : '/analytics/compare', ui, {
    wrapper: Wrapper,
  });
}

export const mockCompareRuns = {
  runsAPI: {
    get: vi.fn<typeof runsAPI.get>(),
    list: vi.fn<typeof runsAPI.list>(),
    compare: vi.fn<typeof runsAPI.compare>(),
    facets: vi.fn<typeof runsAPI.facets>(),
    getEvents: vi.fn<typeof runsAPI.getEvents>(),
    eventKinds: vi.fn<typeof runsAPI.eventKinds>(),
  },
} satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>;

export const mockCompareMetrics = {
  metricsAPI: { list: vi.fn<typeof metricsAPI.list>() },
} satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>;

export const session = { role: undefined as string | undefined };

export const mockCompareAuth = {
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    isWorkspaceReady: true,
    principal: session.role ? { active_workspace: { id: 'w', role: session.role } } : null,
  }),
};

// happy-dom cannot paint a canvas, so the options handed to ECharts, and the patches merged
// into a live chart through its instance, are what gets asserted.
export const charted = { options: [] as unknown[], patches: [] as unknown[] };
export const mockCompareChart = {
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
        containPixel: () => true,
        convertFromPixel: (_axis: unknown, x: number) => (x - 60) / 10,
        convertToPixel: (_axis: unknown, hours: number) => hours * 10 + 60,
      });
    }, [onChartReady]);
    return <div data-testid="echarts" />;
  },
};

export const settleChart = () => act(async () => void (await vi.advanceTimersByTimeAsync(1000)));

export function fakeTimerUser() {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  return userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
}

export async function followUrl({ router }: Awaited<ReturnType<typeof renderView>>) {
  await settleChart();
  return new URLSearchParams(router.state.location.searchStr);
}

export function setupCompareView() {
  // Radix Select needs pointer capture and scrollIntoView, which happy-dom lacks; without them the listbox never opens.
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
    session.role = undefined;
    mockCompareRuns.runsAPI.get.mockImplementation(async (runId) =>
      runDetailFixture({ id: runId, data_revision: '0', catalog_fingerprint: 'a'.repeat(64) })
    );
    window.localStorage.clear();
    mockCompareRuns.runsAPI.list.mockImplementation(async (params) => {
      const ids = params?.ids ?? [RUN_A, RUN_B];
      return {
        runs: ids.map((id) => ({ ...runSummary(id, `run_${id[0]}`), data_revision: '0' })),
        total: ids.length,
        limit: 50,
        offset: 0,
      };
    });
    mockCompareRuns.runsAPI.facets.mockResolvedValue({
      total: 2,
      facets: {
        ...emptyRunFacets,
        program: { buckets: [{ value: 'FP-MAB-411', count: 2 }], missing_count: 0 },
        site: { buckets: [{ value: 'Singapore MSAT', count: 2 }], missing_count: 0 },
      },
    });
    mockCompareRuns.runsAPI.getEvents.mockResolvedValue({ run_id: RUN_A, events: [], total: 0 });
    mockCompareRuns.runsAPI.eventKinds.mockResolvedValue(
      Object.entries({
        inoculation: 'Inoculation',
        induction: 'Induction or production start',
        temperature_shift: 'Temperature shift',
        feed: 'Feed',
      }).map(([code, label], position) => ({
        code,
        label,
        position,
        aliases: [],
        retired_at: null,
      }))
    );
    mockCompareMetrics.metricsAPI.list.mockResolvedValue({
      metrics: [{ code: 'product_concentration', measurement_category: 'process_variable' }],
      total: 1,
    } as never);
    mockCompareRuns.runsAPI.compare.mockResolvedValue(comparison([series(RUN_A), series(RUN_B)]));
  });
}
