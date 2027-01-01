import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ComponentProps } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  type ApiFetchStub,
  deferredReply,
  type RecordedRequest,
  type Reply,
  refusal,
  stubApiFetch,
} from '@/__tests__/fetch-stub';
import { selectedMetricFixture } from '@/__tests__/fixtures/response';
import {
  makeAssay,
  makeSample,
  runDataWireFixture,
  runPhaseFixture,
} from '@/__tests__/fixtures/run';
import { renderApp } from '@/__tests__/test-app';
import type { MetricPanel } from '@/components/charts/metric-panel';
import { DataTab } from '@/features/runs/components/data-tab';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { components } from '@/lib/api/generated/openapi';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';

// ECharts mounts on a canvas happy-dom cannot paint; the stub reports the data it was given.
vi.mock('@/components/charts/metric-panel', () => ({
  MetricPanel: ({
    chart,
    footnote,
    groupId,
    onZoomChange,
    onCursorChange,
    onYScaleChange,
  }: ComponentProps<typeof MetricPanel>) => (
    <section
      data-testid="metric-panel"
      data-metric={chart.metricName}
      data-slot-index={chart.slot}
      data-group={groupId}
      data-x-mode={chart.xMode}
      data-x-domain={chart.xDomain.join('-')}
      data-band={
        chart.productionBand ? `${chart.productionBand.from}-${chart.productionBand.to}` : ''
      }
      data-assays={chart.assayPoints?.length}
      data-flagged={chart.flaggedPoints.length}
      data-y-scale={chart.yScale}
    >
      {footnote}
      <button type="button" onClick={() => onZoomChange?.([2, 8])}>
        Zoom {chart.metricName}
      </button>
      <button type="button" onClick={() => onCursorChange?.(6)}>
        Hover {chart.metricName}
      </button>
      <button type="button" onClick={() => onYScaleChange?.('log')}>
        Log {chart.metricName.split(' · Acquisition')[0]}
      </button>
    </section>
  ),
}));
vi.mock('@/components/charts/echart', () => ({ EChart: () => <canvas /> }));

type Schemas = components['schemas'];
type WireRunData = Schemas['RunDataResponse'];
type WireVariable = Schemas['RunDataVariable'];
type Assay = ReturnType<typeof makeAssay>;

const RUN_ID = 'run-1';
const CATALOG = 'a'.repeat(64);
const DATA = '/api/runs/{run_id}/data';
const INGESTIONS = '/api/runs/{run_id}/ingestions';

/** A six-hourly, continuous series, as the server reports every fixture series here. */
function series(
  code: string,
  name: string,
  unit: string | null,
  values: number[],
  times = [0, 6, 12]
): WireVariable {
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(undefined, { unit_symbol: unit }),
    observation_origins: times.map((_, index) => fixtureOrigin(index)),
    series_id: code,
    variable_name: code,
    variable_display_name: name,
    unit,
    times,
    values,
    qualities: 'good',
    median_interval_hours: 6,
    breaks: [],
    terminal_gap_reason: null,
    original_point_count: times.length,
    downsampled: false,
  };
}

const variables = [
  series('ph', 'Acidity (pH)', null, [7.1, 7, 6.9]),
  series('do', 'Dissolved Oxygen', '%', [95, 60, 41]),
  series('temperature', 'Temperature', 'C', [37, 37, 37]),
  series('agitation', 'Agitation Rate', 'RPM', [95, 95, 135]),
  series('vessel_weight', 'Vessel Weight', 'kg', [1.7, 1.8, 1.9]),
];
const OD = 'Optical Density (600nm)';
const noPoints = { times: [], values: [], observation_origins: [], original_point_count: 0 };

const catalog = [
  ...variables.map(({ variable_name, variable_display_name }) => ({
    code: variable_name,
    display_name: variable_display_name,
    measurement_category: 'process_variable' as const,
  })),
  { code: 'od_600', display_name: OD, measurement_category: 'offline_assay' as const },
];

const sample = makeSample({ id: 'sample-1', sample_code: 'S-1', sample_time_hours: 6 });
const assayResult = makeAssay({
  acquisition_id: FIXTURE_ACQUISITION_ID,
  acquisition_source_segment_id: null,
  observation_origin: fixtureOrigin(),
  descriptor: fixtureDescriptor(undefined, { unit_symbol: null }),
  id: 'result-1',
  sample_id: 'sample-1',
  metric_code: 'od_600',
  metric_display_name: OD,
  value_numeric: 4.2,
  unit_symbol: null,
  canonical_value_numeric: 4.2,
  canonical_unit_symbol: null,
  canonical_status: 'converted',
  quality: 'suspect',
});

function phase(phase_type: 'batch' | 'production', start_time_hours: number, end: number) {
  return runPhaseFixture({
    id: phase_type,
    run_id: RUN_ID,
    phase_type,
    start_time_hours,
    end_time_hours: end,
  });
}

interface RunDataOverrides
  extends Partial<Omit<WireRunData, 'assay_results' | 'assay_censored_results'>> {
  assays?: Assay[];
  censored?: Assay[];
}

/** The run as served. A request that names metrics gets only those back. */
function runData(
  { assays = [assayResult], censored = [], ...overrides }: RunDataOverrides = {},
  query?: URLSearchParams
): WireRunData {
  const origin = {
    run_origin_ts_utc: overrides.origin_ts_utc ?? null,
    run_origin_kind: overrides.origin_kind ?? null,
  };
  const metrics = query?.getAll('metrics') ?? [];
  const requested = (code: string) => metrics.length === 0 || metrics.includes(code);
  const assayGroups = (results: Assay[]) =>
    results
      .filter((result) => requested(result.metric_code))
      .map((result, position): Schemas['RunAssayPlotGroup'] => {
        const descriptor = result.descriptor ?? fixtureDescriptor();
        return {
          acquisition_id: FIXTURE_ACQUISITION_ID,
          metric_code: result.metric_code,
          metric_display_name: result.metric_display_name,
          canonical_status: result.canonical_status,
          unit_symbol: result.unit_symbol,
          descriptor: {
            ...descriptor,
            acquisition: {
              ...descriptor.acquisition,
              source_kind: 'assay',
              native_origin: { schema_version: 1, kind: 'sample_collection' },
            },
            view: { ...descriptor.view, ...origin },
          },
          positions: [position],
          ids: [result.id],
          sample_ids: [result.sample_id],
          observation_origins: [result.observation_origin],
          reported_values: [result.value_numeric],
          canonical_values: [result.canonical_value_numeric],
          qualities: [result.quality],
          censoring: [result.censoring],
        };
      });
  return runDataWireFixture({
    data_revision: '0',
    samples: [sample],
    sample_total: 1,
    assay_results: assayGroups(assays),
    assay_result_total: assays.length,
    assay_censored_results: assayGroups(censored),
    assay_censored_total: censored.length,
    phases: [phase('batch', 0, 4), phase('production', 4, 12)],
    metric_definitions: catalog.map(({ code, measurement_category }) => ({
      code,
      measurement_category,
    })),
    unified_time: [0, 6, 12],
    ...overrides,
    variables: (overrides.variables ?? variables)
      .filter((entry) => requested(entry.variable_name))
      .map((entry) => ({
        ...entry,
        descriptor: { ...entry.descriptor, view: { ...entry.descriptor.view, ...origin } },
      })),
  });
}

let api: ApiFetchStub;
const serveData = (reply: Reply<WireRunData>) => api.on('get', DATA, reply);
const dataQueries = () => api.requestsTo('get', DATA).map(({ query }) => query);
const asksForInvalidated = (query: URLSearchParams) => query.get('quality') === 'good,suspect,bad';
const isBounded = ({ query }: RecordedRequest) => query.has('start_hours');

/** Serves five more metrics than `MAX_PLOTTED_METRICS`, and returns their codes. */
function serveWideRun(): string[] {
  const wide = Array.from({ length: 17 }, (_, index) =>
    series(`m${String(index + 1).padStart(2, '0')}`, `Metric ${index + 1}`, 'g/L', [1, 2, 3])
  );
  const codes = wide.map((variable) => variable.variable_name);
  serveData(
    runData({
      variables: wide,
      assays: [],
      metric_definitions: codes.map((code) => ({
        code,
        measurement_category: 'process_variable',
      })),
    })
  );
  return codes;
}

function dataTab(props: Partial<ComponentProps<typeof DataTab>> = {}) {
  return (
    <DataTab
      runName="Test Run"
      catalogFingerprint={CATALOG}
      runId={RUN_ID}
      dataRevision="0"
      hasGasSource={false}
      {...props}
    />
  );
}

async function renderTab(search = '', props?: Partial<ComponentProps<typeof DataTab>>) {
  const url = search ? `/runs/${RUN_ID}?${search}` : `/runs/${RUN_ID}`;
  return { ...(await renderApp(dataTab(props), { url })), user: userEvent.setup() };
}

async function renderPanels(...args: Parameters<typeof renderTab>) {
  const view = await renderTab(...args);
  return { ...view, panels: await screen.findAllByTestId('metric-panel') };
}

const panelMetrics = () =>
  screen.getAllByTestId('metric-panel').map((panel) => panel.getAttribute('data-metric'));
const panelOf = (metric: string) =>
  screen
    .getAllByTestId('metric-panel')
    .find((panel) => panel.getAttribute('data-metric') === metric);

beforeEach(() => {
  api = stubApiFetch();
  serveData(runData());
  api.on('get', INGESTIONS, { run_id: RUN_ID, jobs: [] });
  api.on('get', '/api/metrics/{code}', ({ pathParams: { code } }) => {
    const metric = catalog.find((entry) => entry.code === code);
    return metric
      ? metricFixture(code, metric.display_name, {
          measurement_category: metric.measurement_category,
        })
      : refusal(404, 'Not Found');
  });
});

describe('DataTab cache address', () => {
  const mismatch = (revision: string, fingerprint: string) =>
    refusal(409, {
      code: 'run_data_revision_mismatch',
      current_data_revision: revision,
      current_catalog_fingerprint: fingerprint,
    });

  it('names the server release beside the revision and catalog', async () => {
    await renderPanels('', { serverRelease: 'sha-first' });
    expect(Object.fromEntries(dataQueries()[0])).toMatchObject({
      rev: '0',
      catalog: CATALOG,
      release: 'sha-first',
    });
  });

  it('asks for a fresh run record when only the release is stale', async () => {
    serveData(mismatch('0', CATALOG));
    const onDataRevisionObserved = vi.fn();
    await renderTab('', { serverRelease: 'sha-first', onDataRevisionObserved });

    await waitFor(() => expect(onDataRevisionObserved).toHaveBeenCalled());
    expect(onDataRevisionObserved.mock.calls.every((call) => call.length === 0)).toBe(true);
  });

  it('installs the current revision and catalog when they are stale', async () => {
    serveData(mismatch('3', 'b'.repeat(64)));
    const onDataRevisionObserved = vi.fn();
    await renderTab('', { serverRelease: 'sha-first', onDataRevisionObserved });

    await waitFor(() => expect(onDataRevisionObserved).toHaveBeenCalledWith('3', 'b'.repeat(64)));
  });
});

describe('DataTab default view', () => {
  it('opens on all available metrics', async () => {
    await renderPanels();
    expect(panelMetrics()).toHaveLength(6);
    expect(screen.queryByTestId('metric-cap-note')).not.toBeInTheDocument();
    expect(screen.queryByTestId('run-overlay-chart')).not.toBeInTheDocument();
  });

  it('opens an unavailable preset link with an empty plot selection', async () => {
    await renderTab('preset=metabolites');
    expect(await screen.findByText('No metrics selected')).toBeInTheDocument();
  });

  it('links the preset panels with shared bounds, ordered colors and removable chips', async () => {
    const { panels } = await renderPanels('preset=process');
    expect(new Set(panels.map((panel) => panel.getAttribute('data-group'))).size).toBe(1);
    expect(panels.map((panel) => panel.getAttribute('data-slot-index'))).toEqual([
      '0',
      '1',
      '2',
      '3',
      '4',
    ]);
    for (const panel of panels) {
      expect(panel).toHaveAttribute('data-x-domain', '0-12');
      expect(panel).toHaveAttribute('data-y-scale', 'linear');
    }
    expect(screen.getAllByTestId('metric-chip')).toHaveLength(5);
    expect(screen.getByRole('button', { name: 'Remove Acidity (pH)' })).toBeInTheDocument();
  });
});

describe('DataTab panel footnotes', () => {
  it('says what the server decimated, and that the extrema survived', async () => {
    serveData(
      runData({
        variables: [{ ...variables[0], original_point_count: 50_000, downsampled: true }],
      })
    );
    const { panels } = await renderPanels('preset=process');
    expect(panels).toHaveLength(1);
    expect(panels[0]).toHaveTextContent('showing 3 of 50,000 points · extrema preserved');
  });

  it('claims nothing about decimation when the server did none', async () => {
    const { panels } = await renderPanels('preset=process');
    expect(panels[0]).toHaveTextContent('showing 3 points');
    expect(panels[0]).not.toHaveTextContent('extrema preserved');
  });

  it('puts an offline result on the panel of its metric and says it was never downsampled', async () => {
    const { panels } = await renderPanels('preset=growth');
    expect(panels).toHaveLength(1);
    expect(panels[0]).toHaveAttribute('data-metric', OD);
    expect(panels[0]).toHaveAttribute('data-assays', '1');
    expect(panels[0]).toHaveTextContent('1 independent assay observation · no downsampling');
  });

  it('keeps an unconvertible assay result off the panel and says so', async () => {
    serveData(
      runData({
        assays: [{ ...assayResult, unit_symbol: 'RPM', canonical_status: 'unconvertible' }],
      })
    );
    await renderTab('preset=growth');

    await screen.findByTestId('run-data-empty-state');
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
    const notice = screen.getByTestId('unit-resolution-notice');
    expect(notice).toHaveTextContent('od_600 (RPM)');
    expect(notice).toHaveTextContent('1 results');
  });

  it('draws a censored result on the panel of its metric, apart from the flagged ones', async () => {
    serveData(runData({ assays: [], censored: [{ ...assayResult, censoring: 'left' }] }));
    const { panels } = await renderPanels('preset=growth');
    expect(panels).toHaveLength(1);
    expect(panels[0]).toHaveAttribute('data-metric', OD);
    expect(panels[0]).toHaveAttribute('data-assays', '1');
    expect(screen.getByTestId('censored-marker-note')).toBeInTheDocument();
    expect(screen.queryByTestId('flag-marker-note')).not.toBeInTheDocument();
  });

  it('plots a converted assay on the panel of its metric whatever unit it reported', async () => {
    serveData(runData({ assays: [{ ...assayResult, unit_symbol: 'mg/L' }] }));
    const { panels } = await renderPanels('preset=growth');
    expect(panels[0]).toHaveAttribute('data-assays', '1');
    expect(screen.queryByTestId('unit-resolution-notice')).not.toBeInTheDocument();
  });

  it('shows an endpoint plate without a clock, curve or empty state', async () => {
    serveData(
      runData({
        variables: [],
        assays: [],
        unified_time: [],
        endpoints: [
          {
            sample_code: 'A1',
            data_source_id: RUN_ID,
            row_number: 2,
            field: 'OD',
            name: 'OD',
            value: 0.1,
            unit: null,
            quality: 'good',
          },
        ],
      })
    );
    await renderTab();
    const table = await screen.findByRole('table', { name: 'Samples without a time' });
    expect(within(table).getByRole('cell', { name: 'A1' })).toBeVisible();
    expect(within(table).getByRole('cell', { name: '0.1' })).toBeVisible();
    expect(screen.queryByText('No readings available to plot')).not.toBeInTheDocument();
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
  });

  it('reports a column whose unit symbol matched no unit', async () => {
    serveData(
      runData({
        warnings: [
          {
            code: 'unit_unresolved',
            message: '2 rows in 1 columns report a unit symbol that matches no unit',
            count: 2,
            detail: [
              {
                column_name: 'Glucose (grams/L)',
                unit_symbol: 'grams/L',
                row_count: 2,
                reason: 'unresolved',
              },
            ],
          },
        ],
      })
    );
    await renderPanels();
    expect(screen.getByTestId('unit-resolution-notice')).toHaveTextContent('Glucose (grams/L)');
    expect(screen.getByRole('link', { name: /Review units in Mappings/ })).toHaveAttribute(
      'href',
      `/runs/${RUN_ID}?tab=mappings`
    );
  });
});

describe('DataTab diagnostic quality', () => {
  const diagnosticRunData = () =>
    runData({
      quality_filter: ['good', 'suspect', 'bad'],
      variables: variables.map((entry) =>
        entry.variable_name === 'ph' ? { ...entry, qualities: ['good', 'bad', 'good'] } : entry
      ),
    });
  const invalidatedToggle = { name: /Show invalidated points/ };
  const flagNote = 'Hollow circles are suspect points, hollow diamonds invalidated ones';

  beforeEach(() =>
    serveData(({ query }) => (asksForInvalidated(query) ? diagnosticRunData() : runData()))
  );

  it('asks for invalidated points, labels the view, and flags them on the panel', async () => {
    const { user } = await renderPanels('preset=process');
    expect(dataQueries().some((query) => query.has('quality'))).toBe(false);
    await user.click(screen.getByRole('checkbox', invalidatedToggle));

    expect(await screen.findByTestId('diagnostic-quality-banner')).toHaveTextContent(
      'Diagnostic view'
    );
    expect(panelOf('Acidity (pH)')).toHaveAttribute('data-flagged', '1');
    expect(screen.getByTestId('flag-marker-note')).toHaveTextContent(flagNote);
    fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 100, clientY: 100 });
    await user.click(screen.getByRole('button', { name: 'Hover Acidity (pH)' }));
    expect((await screen.findByTestId('metric-hover-card')).lastElementChild).toHaveTextContent(
      'Bad: Acidity (pH)'
    );

    await user.click(screen.getByRole('checkbox', invalidatedToggle));
    await waitFor(() =>
      expect(screen.queryByTestId('diagnostic-quality-banner')).not.toBeInTheDocument()
    );
    expect(screen.queryByTestId('flag-marker-note')).not.toBeInTheDocument();
    expect(panelOf('Acidity (pH)')).toHaveAttribute('data-flagged', '0');
  });

  // The label follows the response, not the checkbox, so a server that ignores or
  // clamps the request cannot leave the view claiming to show invalidated points.
  it('leaves the label off when the server answers with the default set', async () => {
    serveData(runData());
    const { user, queryClient } = await renderPanels('preset=process');
    await user.click(screen.getByRole('checkbox', invalidatedToggle));

    await waitFor(() => expect(dataQueries().some(asksForInvalidated)).toBe(true));
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));
    expect(screen.queryByTestId('diagnostic-quality-banner')).not.toBeInTheDocument();
  });

  // The overlay marks flagged points, so no layout may hold the toggle off.
  it('asks for the diagnostic read in the overlay layout as well', async () => {
    const { user } = await renderTab('preset=process&layout=overlay');
    await screen.findByTestId('run-overlay-chart');
    const toggle = screen.getByRole('checkbox', invalidatedToggle);
    expect(toggle).not.toBeDisabled();
    expect(screen.queryByTestId('flag-marker-note')).not.toBeInTheDocument();

    await user.click(toggle);
    expect(await screen.findByTestId('diagnostic-quality-banner')).toBeInTheDocument();
    expect(screen.getByTestId('flag-marker-note')).toHaveTextContent(flagNote);
  });

  it('keeps the diagnostic toggle reachable when every point is invalidated', async () => {
    serveData(({ query }) =>
      asksForInvalidated(query)
        ? diagnosticRunData()
        : runData({ unified_time: [], variables: [], assays: [] })
    );
    const { user } = await renderTab();
    const toggle = await screen.findByRole('checkbox', invalidatedToggle);
    expect(screen.getByTestId('run-data-empty-state')).toBeInTheDocument();

    await user.click(toggle);
    expect(await screen.findByTestId('diagnostic-quality-banner')).toBeInTheDocument();
    expect(await screen.findAllByTestId('metric-panel')).not.toHaveLength(0);
  });
});

describe('DataTab controls', () => {
  it('a metric added by a new revision appears while a filtered and zoomed read is active', async () => {
    const filtered = deferredReply<WireRunData>();
    const manifest = deferredReply<WireRunData>();
    const added = { data_revision: '1', variables: variables.slice(0, 2), assays: [] };
    serveData(({ query }) => {
      if (query.get('rev') === '0')
        return runData({ variables: variables.slice(0, 1), assays: [] }, query);
      return query.has('metrics') ? filtered.promise : manifest.promise;
    });
    const { user, rerender } = await renderTab('all=1');
    await screen.findByRole('button', { name: 'Remove Acidity (pH)' });
    await user.click(screen.getByRole('button', { name: 'Zoom Acidity (pH)' }));
    await waitFor(() =>
      expect(dataQueries().some((query) => query.get('start_hours') === '2')).toBe(true)
    );

    rerender(dataTab({ dataRevision: '1' }));
    const newlyFiltered = () =>
      dataQueries().find((query) => query.get('rev') === '1' && query.has('metrics'));
    await waitFor(() => expect(newlyFiltered()).toBeDefined());
    await act(async () => filtered.resolve(runData(added, newlyFiltered())));
    expect(screen.getByRole('button', { name: 'Remove Acidity (pH)' })).toBeInTheDocument();
    const addedChip = { name: 'Remove Dissolved Oxygen' };
    expect(screen.queryByRole('button', addedChip)).not.toBeInTheDocument();
    await act(async () => manifest.resolve(runData(added)));
    expect(await screen.findByRole('button', addedChip)).toBeInTheDocument();
  });

  it('a metric removed by a new revision stops being offered and requested', async () => {
    serveData(({ query }) => {
      const rev = query.get('rev') ?? '0';
      const kept = variables.slice(0, rev === '0' ? 2 : 1);
      // An assay the bounded read left out keeps it from standing in for the selected metrics.
      const incomplete = { assays: [], assay_result_total: 1 };
      return runData({ data_revision: rev, variables: kept, ...incomplete }, query);
    });
    const { rerender } = await renderTab('metrics=ph,do');
    const removed = { name: 'Remove Dissolved Oxygen' };
    await screen.findByRole('button', removed);

    rerender(dataTab({ dataRevision: '1' }));
    await waitFor(() => expect(screen.queryByRole('button', removed)).not.toBeInTheDocument());
    await waitFor(() => {
      const last = api.lastRequest('get', DATA).query;
      expect(last.get('rev')).toBe('1');
      expect(last.getAll('metrics')).toEqual(['ph']);
    });
  });

  it('debounces a bounded read, keeps the last chart visible, and aborts it on reset', async () => {
    serveData((request) => (isBounded(request) ? deferredReply<WireRunData>().promise : runData()));
    const { user } = await renderPanels('preset=process');
    await user.click(screen.getByRole('button', { name: 'Zoom Acidity (pH)' }));

    const boundedReads = () => api.requestsTo('get', DATA).filter(isBounded);
    await waitFor(() => expect(boundedReads()).toHaveLength(1));
    const [{ query, signal }] = boundedReads();
    expect(query.getAll('metrics')).toEqual([
      'ph',
      'do',
      'temperature',
      'agitation',
      'vessel_weight',
    ]);
    expect(Object.fromEntries(query)).toMatchObject({
      rev: '0',
      max_points: '1000',
      start_hours: '2',
      end_hours: '8',
    });
    expect(screen.getAllByTestId('metric-panel')).toHaveLength(5);
    expect(screen.getByText('Updating the visible window…')).toBeInTheDocument();

    expect(signal?.aborted).toBe(false);
    await user.click(screen.getByRole('button', { name: 'Reset zoom' }));
    await waitFor(() => expect(signal?.aborted).toBe(true));
    expect(screen.getAllByTestId('metric-panel')).toHaveLength(5);
  });

  it('writes the preset to the URL and drops any hand-picked metrics', async () => {
    const { router, user } = await renderPanels('metrics=ph,do');
    await user.click(screen.getByRole('radio', { name: 'Process' }));

    await waitFor(() => expect(router.state.location.href).toBe(`/runs/${RUN_ID}?preset=process`));
    expect(router.history.length).toBe(1);
  });

  it('writes the plotted metrics when a chip is removed', async () => {
    const { router, user } = await renderPanels('preset=process');
    await user.click(screen.getByRole('button', { name: 'Remove Acidity (pH)' }));

    await waitFor(() =>
      expect(router.state.location.href).toBe(
        `/runs/${RUN_ID}?preset=process&metrics=do%2Ctemperature%2Cagitation%2Cvessel_weight`
      )
    );
    expect(router.history.length).toBe(1);
  });

  it('reads as Custom once the chips no longer match a preset', async () => {
    await renderPanels('preset=process&metrics=ph,do');
    expect(screen.getByRole('radio', { name: 'Custom' })).toHaveAttribute('aria-checked', 'true');
  });

  it('lets the reader return to the default preset', async () => {
    await renderPanels();
    const showAll = screen.getByRole('checkbox', { name: /Show all/ });
    expect(showAll).toHaveAttribute('aria-checked', 'true');
    expect(showAll.closest('div')).toHaveTextContent('Show all 6 metrics');
  });

  it('plots everything the run carries once "show all" is asked for', async () => {
    await renderPanels('all=1');
    expect(panelMetrics()).toHaveLength(6);
  });

  it('says how many it will plot when the run carries more than the cap', async () => {
    serveWideRun();
    await renderTab();
    const showAll = await screen.findByRole('checkbox', { name: /Show first/ });
    expect(showAll.closest('div')).toHaveTextContent('Show first 12 of 17 metrics');
    expect(screen.queryByText(/Show all/)).not.toBeInTheDocument();
  });

  it('plots the cap, and names the metrics it left out', async () => {
    serveWideRun();
    await renderPanels('all=1');
    expect(panelMetrics()).toHaveLength(12);
    expect(screen.getByTestId('metric-cap-note')).toHaveTextContent(
      'Plotting the first 12 metrics; 5 are not plotted — remove a chip and use Add metric to swap one in.'
    );
  });

  it('caps a hand-written ?metrics= list too, and says so', async () => {
    await renderPanels(`metrics=${serveWideRun().join(',')}`);
    expect(panelMetrics()).toHaveLength(12);
    expect(screen.getByTestId('metric-cap-note')).toHaveTextContent('5 are not plotted');
  });

  it('offers only the four presets while the chips match one', async () => {
    await renderPanels('preset=growth');
    const presets = within(screen.getByRole('radiogroup', { name: 'Metric preset' }));
    expect(presets.getAllByRole('radio').map((radio) => radio.textContent)).toEqual([
      'Growth',
      'Metabolites',
      'Process',
      'Gases',
    ]);
    expect(presets.getByRole('radio', { name: 'Metabolites' })).toBeDisabled();
  });

  it('shows Custom selected, and inert, once the chips are hand-picked', async () => {
    const { router, user } = await renderPanels('metrics=ph,do');
    const custom = screen.getByRole('radio', { name: 'Custom' });
    expect(custom).toHaveAttribute('aria-checked', 'true');
    expect(custom).not.toBeDisabled();

    const writes = vi.fn();
    router.history.subscribe(writes);
    await user.click(custom);

    expect(writes).not.toHaveBeenCalled();
    expect(panelMetrics()).toEqual(['Acidity (pH)', 'Dissolved Oxygen']);
  });

  it('offers Clock time only when the run has a start to convert against', async () => {
    await renderPanels();
    expect(screen.getByRole('radio', { name: 'Clock time' })).toBeDisabled();
  });

  it('hands the panels the x mode named in the URL', async () => {
    serveData(runData({ origin_ts_utc: '2026-08-17T02:00:00Z', origin_kind: 'declared' }));
    const { panels } = await renderPanels('x=clock');
    expect(panels).toHaveLength(6);
    expect(panels[0]).toHaveAttribute('data-x-mode', 'clock');
  });
});

describe('DataTab overlay', () => {
  it('replaces the grid with one chart when the URL asks for it', async () => {
    await renderTab('layout=overlay&preset=process');

    const overlay = await screen.findByTestId('run-overlay-chart');
    const legend = within(overlay).getByRole('list', { name: 'Legend' });
    expect(
      within(legend)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['Acidity (pH)left', 'Dissolved Oxygenright']);
    expect(overlay).toHaveTextContent(
      'Temperature, Agitation Rate, Vessel Weight remain in Panels view.'
    );
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
  });
});

describe('DataTab empty states', () => {
  const nothingMapped = () => runData({ unified_time: [], variables: [], assays: [] });

  it('explains an ingestion that mapped no columns instead of drawing an empty grid', async () => {
    serveData(nothingMapped());
    await renderTab();

    expect(await screen.findByTestId('run-data-empty-state')).toBeInTheDocument();
    expect(screen.getByText(/produced no mapped columns/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Upload run data' })).toBeInTheDocument();
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
  });

  it.each(['technician', 'viewer'] as const)('links the failed upload for a %s', async (role) => {
    serveData(nothingMapped());
    api.on('get', INGESTIONS, {
      run_id: RUN_ID,
      jobs: [
        {
          id: 'job-1',
          data_source_id: 'ds-1',
          status: 'dead_letter',
          current_step: null,
          completed_at: null,
          created_at: '2026-10-09T12:00:00Z',
        },
      ],
    });
    await renderApp(dataTab(), { url: `/runs/${RUN_ID}`, auth: { role } });
    expect(await screen.findByRole('heading', { name: 'Import failed' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'See why the import failed' })).toHaveAttribute(
      'href',
      '/data-library?ingestion=job-1'
    );
    const retry = screen.queryByRole('link', { name: 'Try another upload' });
    if (role === 'viewer') expect(retry).toBeNull();
    else expect(retry).toHaveAttribute('href', '/upload');
  });

  it.each(['completed', 'archived_by_worker'])(
    'refreshes when the running ingestion changes to %s',
    async (nextStatus) => {
      const serveJob = (status: string) =>
        api.on('get', /\/ingestions$/, {
          run_id: RUN_ID,
          jobs: [
            {
              id: 'job-1',
              data_source_id: 'ds-1',
              status,
              current_step: null,
              completed_at: null,
              created_at: '2026-10-09T12:00:00Z',
            },
          ],
        });
      serveJob('running');
      serveData(nothingMapped());
      const onDataRevisionObserved = vi.fn();
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        await renderTab('', { onDataRevisionObserved });

        const processing = await screen.findByTestId('run-data-processing-state');
        expect(processing).toHaveTextContent('Processing upload');
        expect(processing).toHaveTextContent('Running');
        expect(screen.queryByTestId('run-data-empty-state')).not.toBeInTheDocument();

        serveJob(nextStatus);
        await act(async () => vi.advanceTimersByTimeAsync(2000));
        expect(await screen.findByTestId('run-data-empty-state')).toBeInTheDocument();
        expect(screen.queryByText('Processing upload')).toBeNull();
        expect(onDataRevisionObserved).toHaveBeenCalledWith();
      } finally {
        vi.useRealTimers();
      }
    }
  );

  it('explains mapped columns that carried no plottable point', async () => {
    serveData(
      runData({
        samples: [],
        sample_total: 0,
        assays: [],
        phases: [],
        metric_definitions: [],
        unified_time: [],
        variables: [{ ...variables[0], ...noPoints }],
      })
    );
    await renderTab();

    expect(await screen.findByTestId('run-data-empty-state')).toBeInTheDocument();
    expect(
      screen.getByText(/has not been ingested, or every point was curated out/)
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Review column mapping' })).toHaveAttribute(
      'href',
      `/runs/${RUN_ID}?tab=mappings`
    );
  });

  it('uses the page’s empty state when every chip has been removed', async () => {
    await renderTab('metrics=');

    const empty = await screen.findByTestId('no-metrics-empty-state');
    expect(empty).toHaveTextContent('No metrics selected');
    expect(within(empty).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
  });
});

describe('DataTab assay overlay reads', () => {
  it('shows honest counts when the bounded overlay is incomplete', async () => {
    serveData(runData({ sample_total: 5200, assay_result_total: 5100 }));
    await renderTab();

    expect(await screen.findByText(/The assay overlay is incomplete/)).toHaveTextContent(
      'Loaded 1 of 5100 results. Loaded 1 of 5200 samples.'
    );
  });

  it('ignores a superseded load', async () => {
    const superseded = deferredReply<WireRunData>();
    serveData(({ query }) =>
      query.get('rev') === '0' ? superseded.promise : runData({ data_revision: '1', variables: [] })
    );
    const { rerender } = await renderTab();
    await waitFor(() => expect(dataQueries()).toHaveLength(1));
    rerender(dataTab({ dataRevision: '1' }));

    await screen.findAllByTestId('metric-panel');
    await act(async () => superseded.resolve(runData({ assays: [] })));
    expect(panelMetrics()).toEqual([OD]);
  });
});

describe('DataTab phase bands', () => {
  it('bands the production phase on every panel, and nothing else', async () => {
    serveData(runData({ origin_ts_utc: '2026-01-01T00:00:00Z', origin_kind: 'declared' }));
    const { panels } = await renderPanels('preset=process');
    for (const panel of panels) expect(panel).toHaveAttribute('data-band', '4-12');
    expect(screen.getByText(/Production band:/)).toBeInTheDocument();
  });

  it('draws no band for a run that declares no production phase', async () => {
    serveData(runData({ phases: [phase('batch', 0, 12)] }));
    const { panels } = await renderPanels('preset=process');
    for (const panel of panels) expect(panel).toHaveAttribute('data-band', '');
    expect(screen.queryByText(/Production band:/)).not.toBeInTheDocument();
  });
});

it('reserves the grid it is about to fill while the run loads', async () => {
  serveData(deferredReply<WireRunData>().promise);
  await renderTab();

  expect(await screen.findByTestId('data-tab-skeleton')).toBeInTheDocument();
  expect(screen.getAllByTestId('metric-panel-skeleton')).toHaveLength(4);
});

describe('DataTab y axis scale (#803)', () => {
  it('carries `log` from the URL to the panel it names, and to no other', async () => {
    await renderPanels('preset=process&log=ph');
    expect(panelOf('Acidity (pH)')).toHaveAttribute('data-y-scale', 'log');
    expect(panelOf('Dissolved Oxygen')).toHaveAttribute('data-y-scale', 'linear');
  });

  it('writes the choice to the URL, keyed by metric code', async () => {
    const { router, user } = await renderPanels('preset=process');
    await user.click(screen.getByRole('button', { name: 'Log Acidity (pH)' }));

    await waitFor(() =>
      expect(router.state.location.href).toBe(`/runs/${RUN_ID}?preset=process&log=ph`)
    );
    expect(router.history.length).toBe(1);
  });
});

describe('DataTab requested metric without a canonical unit (#1264)', () => {
  const withheldOd600: Schemas['RunEligibilityExclusion'] = {
    run_id: '00000000-0000-4000-8000-000000001264',
    acquisition_id: '00000000-0000-4000-8000-000000000001',
    measurement_type_id: '00000000-0000-4000-8000-000000000002',
    variable_name: 'od_600',
    unit_id: null,
    unit: null,
    ineligibility_reason: 'canonical_unit_missing',
    count: 2,
  };
  const withheld = { assays: [], assay_eligibility_exclusions: [withheldOd600] };
  const search = 'metrics=ph,od_600';

  beforeEach(() => serveData(({ query }) => runData(withheld, query)));

  it('directs an unclassified metric with no default unit to its catalog entry', async () => {
    const metric = selectedMetricFixture({
      id: '00000000-0000-4000-8000-000000000003',
      code: 'broth_sugar',
      display_name: 'Broth sugar',
    });
    api.on('get', '/api/metric-types/selected', { metrics: [metric], catalogue_epoch: '1' });
    serveData(
      runData({
        assays: [],
        variables: [],
        eligibility_exclusions: [
          {
            ...withheldOd600,
            measurement_type_id: metric.id,
            variable_name: metric.code,
            ineligibility_reason: 'unit_evidence_unreviewed',
            unit: 'g/L',
          },
        ],
      })
    );
    await renderTab();
    expect(await screen.findByRole('link', { name: 'Broth sugar in Metrics' })).toHaveAttribute(
      'href',
      '/data-library/metrics?metric=broth_sugar'
    );
    expect(screen.getByText(/set the quantity kind or default unit/)).toBeVisible();
    expect(screen.queryByRole('link', { name: /mapping/i })).not.toBeInTheDocument();
  });

  it('points to mappings when all uploaded readings were withheld', async () => {
    serveData(runData({ assays: [], variables: [], eligibility_exclusions: [withheldOd600] }));
    await renderTab();
    expect(await screen.findByText('No readings available to plot')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Review column mapping' })).toHaveAttribute(
      'href',
      expect.stringContaining('tab=mappings')
    );
  });

  it('keeps the metric on the chip bar and says why its results are withheld', async () => {
    await renderTab(search);

    const chip = await screen.findByTestId('unavailable-metric-chip');
    expect(chip).toHaveTextContent('Optical Density (600nm)not plotted');
    expect(screen.getByTestId('unavailable-metrics-notice')).toHaveTextContent(
      'Optical Density (600nm) is not plotted: 2 assay results withheld because the metric has no canonical unit. A platform admin assigns canonical units through the reviewed canonical-unit plan; there is no in-app setting.'
    );
    expect(panelMetrics()).toEqual(['Acidity (pH)']);
  });

  it('says no plottable metric is selected when every requested metric is withheld', async () => {
    serveData(runData({ ...withheld, variables: [] }));
    await renderTab('metrics=od_600');

    await screen.findByTestId('unavailable-metric-chip');
    expect(screen.getByTestId('no-metrics-empty-state')).toHaveTextContent(
      'No plottable metrics selected'
    );
    expect(screen.queryByTestId('run-data-empty-state')).not.toBeInTheDocument();
  });

  it('does not blame the catalogue for source observations stored without a canonical unit', async () => {
    serveData(({ query }) =>
      runData({ assays: [], eligibility_exclusions: [withheldOd600] }, query)
    );
    await renderTab(search);

    expect(await screen.findByTestId('unavailable-metrics-notice')).toHaveTextContent(
      'Optical Density (600nm) is not plotted: 2 results withheld; the notes below give each reason.'
    );
  });

  it('keeps the withheld count on the selected-metric read', async () => {
    await renderTab(search);

    await waitFor(() =>
      expect(api.lastRequest('get', DATA).query.getAll('metrics')).toEqual(['ph', 'od_600'])
    );
    expect(
      await screen.findByText('2 assay observations withheld before quality filtering')
    ).toBeInTheDocument();
  });

  it.each([
    ['keeps it requested when another chip is removed', 'Acidity (pH)', 'od_600'],
    ['drops it from the URL when its own chip is removed', OD, 'ph'],
  ])('%s', async (_, chip, remaining) => {
    const { router, user } = await renderTab(search);
    await user.click(await screen.findByRole('button', { name: `Remove ${chip}` }));

    await waitFor(() =>
      expect(router.state.location.href).toBe(`/runs/${RUN_ID}?metrics=${remaining}`)
    );
    expect(router.history.length).toBe(1);
  });
});
