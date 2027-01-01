import { act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { type ReactElement, useLayoutEffect } from 'react';
import { onTestFinished, vi } from 'vitest';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import {
  comparisonRequestFixture,
  emptyRunFacets,
  runDetailFixture,
  runListItemFixture,
} from '@/__tests__/fixtures/run';
import { sessionCapabilities, writableArtifacts } from '@/__tests__/session-capabilities-fixture';
import type { TestUser } from '@/__tests__/test-auth';
import type {
  RunComparisonResponse,
  RunComparisonSeries,
  RunListItem,
} from '@/lib/api/endpoints/runs';
import type { components } from '@/lib/api/generated/openapi';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { cohortXDomain } from '../lib/compare-cohort';
import { cohortTreatments, treatmentPanels } from '../lib/compare-treatments';

export const COMPARE = '/api/runs/compare';
export const METRICS = '/api/runs/compare/metrics';
type CompareRequest = components['schemas']['ComparisonMetricSelection'] &
  Partial<components['schemas']['RunComparisonRequest-Input']>;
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
    calculation_version: 1,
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

type TreatmentGrid = NonNullable<RunComparisonResponse['treatment_grids']>[number];
const grid: TreatmentGrid = {
  panel_id: 'titer',
  panel: {
    metric_id: RUN_A,
    metric_code: 'product_concentration',
    metric_version: 1,
    unit_id: null,
    unit_symbol: 'g/L',
    method: null,
    basis: null,
    frame: 'run_relative',
    source_kind: 'timeseries',
  },
  times: [0, 12],
};

/** A cohort of `sizes` treatments, the answer to each compare request for it, and its URL. */
export function treatmentCohort(
  sizes: readonly number[],
  { withAssay = false, withReference = false } = {}
) {
  let nextId = 0;
  const treatments: NonNullable<RunComparisonResponse['treatments']> = sizes.map((size, index) => ({
    id: `setpoint-${index + 1}`,
    label: `Setpoint ${index + 1}`,
    kind: withReference && index === 0 ? 'reference_run' : 'planned',
    factor_values: [],
    run_ids: Array.from(
      { length: size },
      () => `00000000-0000-4000-8000-${String(++nextId).padStart(12, '0')}`
    ),
  }));
  const ids = treatments.flatMap(({ run_ids }) => run_ids);
  const raw = comparison([], ids);
  if (withReference) {
    raw.runs = raw.runs.map((run) => ({
      ...run,
      experiment_id: treatments[0].run_ids.includes(run.id)
        ? '00000000-0000-4000-8000-0000000000ab'
        : '00000000-0000-4000-8000-0000000000cd',
    }));
  }
  const grids: TreatmentGrid[] = withAssay
    ? [
        grid,
        {
          ...grid,
          panel_id: 'glucose',
          panel: {
            ...grid.panel,
            metric_id: RUN_B,
            metric_code: 'glucose',
            source_kind: 'assay',
          },
        },
      ]
    : [grid];
  const metrics = withAssay
    ? [
        ...raw.metrics,
        { ...raw.metrics[0], variable_name: 'glucose', variable_display_name: 'Glucose' },
      ]
    : raw.metrics;
  const grouped: RunComparisonResponse = {
    ...raw,
    metrics,
    request: { ...raw.request, group_by: 'treatment' },
    alignment: { ...raw.alignment, interpolation: 'linear_bracketed' },
    treatments,
    t_quantiles: { 2: 12.7062, 3: 4.30265272975, 4: 3.18245 },
    treatment_grids: grids,
    treatment_series: grids.flatMap(({ panel_id }) =>
      treatments.map(({ id, run_ids }, index) => {
        const members = panel_id === 'glucose' ? run_ids.slice(0, -1) : run_ids;
        return {
          panel_id,
          treatment_id: id,
          run_ids: members,
          excluded_runs: run_ids
            .slice(members.length)
            .map((run_id) => ({ run_id, reason: 'no_readings' })),
          n: [members.length, members.length],
          mean: members.length ? [4.1 + index, 5 + index] : [null, null],
          sd: members.length >= 2 ? [0.4, 0.4] : [null, null],
          min: members.length >= 2 ? [3.7 + index, 4.6 + index] : [null, null],
          max: members.length >= 2 ? [4.5 + index, 5.4 + index] : [null, null],
        };
      })
    ),
  };
  const respond = (request: CompareRequest): RunComparisonResponse => {
    if (request.group_by !== 'treatment') return { ...raw, metrics };
    return request.include_members ? grouped : { ...grouped, series: [], assay_series: [] };
  };
  return {
    grouped,
    respond,
    search: `runs=${ids.join(',')}&align=elapsed&group=treatment&metrics=${metrics.map(({ variable_name }) => variable_name).join(',')}`,
  };
}

export function serveTreatments(api: ApiFetchStub, ...cohort: Parameters<typeof treatmentCohort>) {
  const { respond, ...served } = treatmentCohort(...cohort);
  serveCompare(api, respond);
  return served;
}

export function treatmentZoomProps(showMembers: boolean) {
  const { grouped: comparison } = treatmentCohort([3]);
  comparison.treatment_grids![0].times = [0, 23.7];
  comparison.series = comparison.runs.map(({ id }) =>
    series(id, { descriptor: { ...series(id).descriptor, metric_id: RUN_A, unit_id: null } })
  );
  const panels = treatmentPanels(
    {
      comparison,
      metricCodes: ['product_concentration'],
      runIds: comparison.request.run_ids,
      units: 'strict',
    },
    cohortTreatments(comparison),
    'sd',
    showMembers
  );
  return {
    panels,
    cohortRunCount: 1,
    group: 'treatment' as const,
    xDomain: cohortXDomain(panels)!,
    xMode: 'relative' as const,
    clockOriginMs: null,
    eventBands: [],
    slotColor: () => 'blue',
    highlightRunId: null,
  };
}

export async function renderView(
  ui: ReactElement,
  search = `runs=${RUN_A},${RUN_B}`,
  role?: TestUser['role']
) {
  const { renderWithProviders } = await import('@/__tests__/test-utils');
  return renderWithProviders(ui, {
    url: search ? `/analytics/compare?${search}` : '/analytics/compare',
    auth: { role },
  });
}

type CompareReply = RunComparisonResponse | Response | Promise<RunComparisonResponse>;

export function serveCompare(
  api: ApiFetchStub,
  respond: RunComparisonResponse | ((request: CompareRequest) => CompareReply)
) {
  const reply = ({ body }: { body: unknown }) =>
    typeof respond === 'function' ? respond(body as CompareRequest) : respond;
  api.on('post', COMPARE, reply);
  api.on('post', METRICS, reply);
}

/** The body of each compare request sent, in order. */
export const compared = (api: ApiFetchStub) =>
  api.requests
    .filter(({ path }) => path === COMPARE || path === METRICS)
    .map(({ body }) => body as CompareRequest);

/** The requests for the drawn series; the others only list the cohort's metrics. */
export const plottedRequests = (api: ApiFetchStub) =>
  api.requestsTo('post', COMPARE).map(({ body }) => body as CompareRequest);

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

/** Two runs with one shared metric, and what the page around the comparison reads. */
export function stubCompareApi(): ApiFetchStub {
  onTestFinished(() => void vi.useRealTimers());
  charted.options = [];
  charted.patches = [];
  const api = stubApiFetch();
  api.on(
    'get',
    '/api/capabilities',
    sessionCapabilities({ workspaceId: 'w', capabilities: { artifacts: writableArtifacts } })
  );
  api.on('get', '/api/runs/{run_id}', ({ pathParams }) =>
    runDetailFixture({
      id: pathParams.run_id,
      data_revision: '0',
      catalog_fingerprint: 'a'.repeat(64),
    })
  );
  api.on('get', '/api/runs', ({ query }) => {
    const asked = query.getAll('ids');
    const ids = asked.length > 0 ? asked : [RUN_A, RUN_B];
    return {
      runs: ids.map((id) => ({ ...runSummary(id, `run_${id[0]}`), data_revision: '0' })),
      total: ids.length,
      limit: 50,
      offset: 0,
    };
  });
  api.on('get', '/api/runs/facets', {
    total: 2,
    facets: {
      ...emptyRunFacets,
      program: { buckets: [{ value: 'FP-MAB-411', count: 2 }], missing_count: 0 },
      site: { buckets: [{ value: 'Singapore MSAT', count: 2 }], missing_count: 0 },
    },
  });
  api.on(
    'get',
    '/api/event-kinds',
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
  api.on('get', '/api/experiments', { experiments: [], total: 0, limit: 200, offset: 0 });
  serveCompare(api, comparison([series(RUN_A), series(RUN_B)]));
  return api;
}
