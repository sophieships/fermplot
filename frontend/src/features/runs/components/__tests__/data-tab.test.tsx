import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { makeAssay, makeSample, runPhaseFixture } from '@/__tests__/fixtures/run';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
  fixtureRunReadFields,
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
  }: {
    chart: {
      metricName: string;
      unit: string | null;
      slot: number;
      xDomain: [number, number];
      xMode: string;
      points: unknown[];
      assayPoints: unknown[];
      flaggedPoints: unknown[];
      productionBand: { from: number; to: number } | null;
      yScale?: string;
    };
    footnote: string;
    groupId: string;
    onZoomChange?: (window: [number, number] | null) => void;
    onCursorChange?: (hours: number | null) => void;
    onYScaleChange?: (scale: 'linear' | 'log') => void;
  }) => (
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
      data-assays={chart.assayPoints.length}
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

vi.mock('@/features/runs/components/run-overlay-chart', () => ({
  RunOverlayChart: ({ variables }: { variables: { variable_name: string }[] }) => (
    <div data-testid="run-overlay-chart">
      {variables.map((variable) => variable.variable_name).join(',')}
    </div>
  ),
}));

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { getData: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: { listForRun: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>
);
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { DataTab } from '@/features/runs/components/data-tab';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import {
  type RunDataResponse,
  type RunDataVariable,
  type RunEligibilityExclusion,
  runsAPI,
} from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import type { IngestionJobStatus } from '@/lib/validation/ingestion-status.schema';

const RUN_ID = 'run-1';

const variables: RunDataVariable[] = [
  {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(undefined, { unit_symbol: null }),
    observation_origins: [0, 6, 12].map((_, index) => fixtureOrigin(index)),
    series_id: 'ph',
    variable_name: 'ph',
    variable_display_name: 'Acidity (pH)',
    unit: null,
    times: [0, 6, 12],
    values: [7.1, 7, 6.9],
  },
  {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(undefined, { unit_symbol: '%' }),
    observation_origins: [0, 6, 12].map((_, index) => fixtureOrigin(index)),
    series_id: 'do',
    variable_name: 'do',
    variable_display_name: 'Dissolved Oxygen',
    unit: '%',
    times: [0, 6, 12],
    values: [95, 60, 41],
  },
  {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(undefined, { unit_symbol: 'C' }),
    observation_origins: [0, 6, 12].map((_, index) => fixtureOrigin(index)),
    series_id: 'temperature',
    variable_name: 'temperature',
    variable_display_name: 'Temperature',
    unit: 'C',
    times: [0, 6, 12],
    values: [37, 37, 37],
  },
  {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(undefined, { unit_symbol: 'RPM' }),
    observation_origins: [0, 6, 12].map((_, index) => fixtureOrigin(index)),
    series_id: 'agitation',
    variable_name: 'agitation',
    variable_display_name: 'Agitation Rate',
    unit: 'RPM',
    times: [0, 6, 12],
    values: [95, 95, 135],
  },
  {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(undefined, { unit_symbol: 'kg' }),
    observation_origins: [0, 6, 12].map((_, index) => fixtureOrigin(index)),
    series_id: 'vessel_weight',
    variable_name: 'vessel_weight',
    variable_display_name: 'Vessel Weight',
    unit: 'kg',
    times: [0, 6, 12],
    values: [1.7, 1.8, 1.9],
  },
  {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(undefined, { unit_symbol: null }),
    observation_origins: [0, 12].map((_, index) => fixtureOrigin(index)),
    series_id: 'od_600',
    variable_name: 'od_600',
    variable_display_name: 'Optical Density (600nm)',
    unit: null,
    times: [0, 12],
    values: [0.4, 8.2],
  },
  // Six-hourly and continuous, as the server reports every fixture series here.
].map(
  (entry): RunDataVariable => ({
    ...entry,
    qualities: entry.times.map(() => 'good'),
    median_interval_hours: 6,
    gap_after: entry.times.map(() => false),
    gap_reasons: entry.times.map(() => null),
    terminal_gap_reason: null,
    original_point_count: entry.times.length,
    downsampled: false,
  })
);

const catalog: (RunDataResponse['metric_definitions'][number] & { display_name: string })[] = [
  { code: 'ph', display_name: 'Acidity (pH)', measurement_category: 'process_variable' },
  { code: 'do', display_name: 'Dissolved Oxygen', measurement_category: 'process_variable' },
  { code: 'temperature', display_name: 'Temperature', measurement_category: 'process_variable' },
  { code: 'agitation', display_name: 'Agitation Rate', measurement_category: 'process_variable' },
  {
    code: 'vessel_weight',
    display_name: 'Vessel Weight',
    measurement_category: 'process_variable',
  },
  {
    code: 'od_600',
    display_name: 'Optical Density (600nm)',
    measurement_category: 'offline_assay',
  },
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
  metric_display_name: 'Optical Density (600nm)',
  value_numeric: 4.2,
  unit_symbol: null,
  canonical_value_numeric: 4.2,
  canonical_unit_symbol: null,
  canonical_status: 'converted',
  quality: 'suspect',
});

function runData(
  overrides: Partial<RunDataResponse> = {},
  params?: Parameters<typeof runsAPI.getData>[1]
): RunDataResponse {
  const result: RunDataResponse = {
    ...fixtureRunReadFields,
    downsampled: false,
    run_id: RUN_ID,
    origin_ts_utc: null,
    origin_kind: null,
    data_revision: '0',
    catalog_fingerprint: 'a'.repeat(64),
    samples: [sample],
    assay_results: [assayResult],
    sample_total: 1,
    assay_result_total: 1,
    assay_censored_results: [],
    assay_censored_total: 0,
    events: [],
    phases: [
      runPhaseFixture({
        id: 'p1',
        run_id: RUN_ID,
        phase_type: 'batch',
        start_time_hours: 0,
        end_time_hours: 4,
      }),
      runPhaseFixture({
        id: 'p2',
        run_id: RUN_ID,
        phase_type: 'production',
        start_time_hours: 4,
        end_time_hours: 12,
      }),
    ],
    metric_definitions: catalog,
    unified_time: [0, 6, 12],
    variables: variables.map((entry) => ({ ...entry })),
    warnings: [],
    quality_filter: ['good', 'suspect'],
    quality_exclusions: [],
    ...overrides,
  };
  const current = result.variables;
  const hasAssay = current.some((entry) => entry.variable_name === 'od_600');
  result.variables = current.filter((entry) => entry.variable_name !== 'od_600');
  if (!hasAssay && !('assay_results' in overrides)) result.assay_results = [];
  result.variables = result.variables.map((entry) => ({
    ...entry,
    descriptor: {
      ...entry.descriptor,
      view: {
        ...entry.descriptor.view,
        run_origin_ts_utc: result.origin_ts_utc,
        run_origin_kind: result.origin_kind,
      },
    },
  }));
  result.assay_results = result.assay_results.map((entry) => ({
    ...entry,
    descriptor: entry.descriptor && {
      ...entry.descriptor,
      acquisition: {
        ...entry.descriptor.acquisition,
        source_kind: 'assay',
        native_origin: { schema_version: 1, kind: 'sample_collection' },
      },
      view: {
        ...entry.descriptor.view,
        run_origin_ts_utc: result.origin_ts_utc,
        run_origin_kind: result.origin_kind,
      },
    },
  }));
  if (params?.metrics) {
    result.variables = result.variables.filter((entry) =>
      params.metrics?.includes(entry.variable_name)
    );
    result.assay_results = result.assay_results.filter((entry) =>
      params.metrics?.includes(entry.metric_code)
    );
  }
  return result;
}

// Five more than `MAX_PLOTTED_METRICS`.
const WIDE_METRIC_COUNT = 17;
const wideVariables = Array.from({ length: WIDE_METRIC_COUNT }, (_, index): RunDataVariable => {
  const code = `m${String(index + 1).padStart(2, '0')}`;
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(undefined, { unit_symbol: 'g/L' }),
    observation_origins: [0, 6, 12].map((_, index) => fixtureOrigin(index)),
    series_id: code,
    variable_name: code,
    variable_display_name: `Metric ${index + 1}`,
    unit: 'g/L',
    times: [0, 6, 12],
    values: [1, 2, 3],
    qualities: ['good', 'good', 'good'],
    median_interval_hours: 6,
    gap_after: [false, false, false],
    gap_reasons: [null, null, null],
    terminal_gap_reason: null,
    original_point_count: 3,
    downsampled: false,
  };
});

function useWideRun(): string[] {
  vi.mocked(runsAPI.getData).mockResolvedValue(
    runData({
      variables: wideVariables,
      metric_definitions: wideVariables.map((variable) => ({
        code: variable.variable_name,
        measurement_category: 'process_variable',
      })),
    })
  );
  return wideVariables.map((variable) => variable.variable_name);
}

function renderTab({
  search = '',
  ...props
}: Partial<Parameters<typeof DataTab>[0]> & { search?: string } = {}) {
  const client = createTestQueryClient();
  return renderAt(
    search ? `/runs/${RUN_ID}?${search}` : `/runs/${RUN_ID}`,
    <DataTab
      runName="Test Run"
      catalogFingerprint={'a'.repeat(64)}
      runId={RUN_ID}
      dataRevision="0"
      hasGasSource={false}
      {...props}
    />,
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    }
  );
}

function panelMetrics(): string[] {
  return screen
    .getAllByTestId('metric-panel')
    .map((panel) => panel.getAttribute('data-metric') ?? '');
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(runsAPI.getData).mockResolvedValue(runData());
  vi.mocked(ingestionsAPI.listForRun).mockResolvedValue({ run_id: RUN_ID, jobs: [] });
  vi.mocked(metricsAPI.get).mockImplementation(async (code) => {
    const metric = catalog.find((entry) => entry.code === code);
    if (!metric) throw new Error(`No metric ${code}`);
    return metricFixture(metric.code, metric.display_name, {
      measurement_category: metric.measurement_category ?? null,
    });
  });
});

describe('DataTab cache address', () => {
  function mismatch(currentDataRevision: string, currentCatalogFingerprint: string) {
    return new APIError(409, 'Conflict', {
      detail: {
        code: 'run_data_revision_mismatch',
        current_data_revision: currentDataRevision,
        current_catalog_fingerprint: currentCatalogFingerprint,
      },
    });
  }

  it('names the server release beside the revision and catalog', async () => {
    await renderTab({ serverRelease: 'sha-first' });

    await screen.findAllByTestId('metric-panel');
    expect(vi.mocked(runsAPI.getData)).toHaveBeenCalledWith(
      RUN_ID,
      expect.objectContaining({ rev: '0', catalog: 'a'.repeat(64), release: 'sha-first' }),
      expect.anything()
    );
  });

  it('asks for a fresh run record when only the release is stale', async () => {
    vi.mocked(runsAPI.getData).mockRejectedValue(mismatch('0', 'a'.repeat(64)));
    const onDataRevisionObserved = vi.fn();
    await renderTab({ serverRelease: 'sha-first', onDataRevisionObserved });

    await waitFor(() => expect(onDataRevisionObserved).toHaveBeenCalled());
    expect(onDataRevisionObserved.mock.calls.every((call) => call.length === 0)).toBe(true);
  });

  it('installs the current revision and catalog when they are stale', async () => {
    vi.mocked(runsAPI.getData).mockRejectedValue(mismatch('3', 'b'.repeat(64)));
    const onDataRevisionObserved = vi.fn();
    await renderTab({ serverRelease: 'sha-first', onDataRevisionObserved });

    await waitFor(() => expect(onDataRevisionObserved).toHaveBeenCalledWith('3', 'b'.repeat(64)));
  });
});

describe('DataTab default view', () => {
  it('opens on a preset rather than on every metric', async () => {
    await renderTab();

    await screen.findAllByTestId('metric-panel');
    expect(panelMetrics()).toEqual(['Optical Density (600nm)']);
  });

  it('opens an unavailable preset link with an empty plot selection', async () => {
    await renderTab({ search: 'preset=metabolites' });

    expect(await screen.findByText('No metrics selected')).toBeInTheDocument();
  });

  it.each([
    ['a cap note, since the cap did not bite', 'metric-cap-note'],
    ['the overlay chart, which is the exception', 'run-overlay-chart'],
  ])('shows no %s', async (_, testId) => {
    await renderTab();

    await screen.findAllByTestId('metric-panel');
    expect(screen.queryByTestId(testId)).not.toBeInTheDocument();
  });

  it('links the preset panels with shared bounds, ordered colors and removable chips', async () => {
    await renderTab({ search: 'preset=process' });

    await screen.findAllByTestId('metric-panel');
    const panels = screen.getAllByTestId('metric-panel');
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
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({
        variables: [{ ...variables[0], original_point_count: 50_000, downsampled: true }],
      })
    );
    await renderTab({ search: 'preset=process' });

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveTextContent('showing 3 of 50,000 points · extrema preserved');
  });

  it('claims nothing about decimation when the server did none', async () => {
    await renderTab({ search: 'preset=process' });

    const panels = await screen.findAllByTestId('metric-panel');
    expect(panels[0]).toHaveTextContent('showing 3 points');
    expect(panels[0]).not.toHaveTextContent('extrema preserved');
  });

  it('says an offline metric was never downsampled', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({
        variables: [{ ...variables[5], times: [], values: [] }, variables[0]],
      })
    );
    await renderTab();

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveTextContent('1 independent assay observation · no downsampling');
  });

  it('puts an offline result on the panel of the metric it measured', async () => {
    await renderTab();

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveAttribute('data-metric', 'Optical Density (600nm)');
    expect(panel).toHaveAttribute('data-assays', '1');
  });

  it('keeps an unconvertible assay result off the panel and says so', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({
        assay_results: [
          {
            ...assayResult,
            unit_symbol: 'RPM',
            canonical_status: 'unconvertible',
          },
        ],
      })
    );
    await renderTab();

    await screen.findByTestId('run-data-empty-state');
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
    const notice = screen.getByTestId('unit-resolution-notice');
    expect(notice).toHaveTextContent('od_600 (RPM)');
    expect(notice).toHaveTextContent('1 results');
  });

  it('draws a censored result on the panel of its metric, apart from the flagged ones', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({
        assay_results: [],
        assay_result_total: 0,
        assay_censored_results: [{ ...assayResult, quality: 'suspect', censoring: 'left' }],
        assay_censored_total: 1,
      })
    );
    await renderTab();

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveAttribute('data-metric', 'Optical Density (600nm)');
    expect(panel).toHaveAttribute('data-assays', '1');
    expect(screen.getByTestId('censored-marker-note')).toBeInTheDocument();
    expect(screen.queryByTestId('flag-marker-note')).not.toBeInTheDocument();
  });

  it('plots a converted assay on the panel of its metric whatever unit it reported', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({
        assay_results: [{ ...assayResult, unit_symbol: 'mg/L' }],
      })
    );
    await renderTab();

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveAttribute('data-assays', '1');
    expect(screen.queryByTestId('unit-resolution-notice')).not.toBeInTheDocument();
  });

  it('reports a column whose unit symbol matched no unit', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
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
    await renderTab();

    await screen.findByTestId('metric-panel');
    expect(screen.getByTestId('unit-resolution-notice')).toHaveTextContent('Glucose (grams/L)');
  });
});

describe('DataTab diagnostic quality', () => {
  function diagnosticRunData() {
    return runData({
      quality_filter: ['good', 'suspect', 'bad'],
      variables: variables.map((entry) =>
        entry.variable_name === 'ph'
          ? { ...entry, qualities: ['good', 'bad', 'good'] }
          : { ...entry }
      ),
    });
  }

  it('asks for invalidated points, labels the view, and flags them on the panel', async () => {
    vi.mocked(runsAPI.getData).mockImplementation((_runId, params) =>
      Promise.resolve(params?.quality === undefined ? runData() : diagnosticRunData())
    );
    await renderTab({ search: 'preset=process' });
    await screen.findAllByTestId('metric-panel');
    const user = userEvent.setup();

    await user.click(screen.getByRole('checkbox', { name: /Show invalidated points/ }));

    expect(await screen.findByTestId('diagnostic-quality-banner')).toHaveTextContent(
      'Diagnostic view'
    );
    expect(runsAPI.getData).toHaveBeenCalledWith(
      RUN_ID,
      expect.objectContaining({ quality: 'good,suspect,bad' }),
      expect.objectContaining({ signal: expect.anything() })
    );
    const acidity = screen
      .getAllByTestId('metric-panel')
      .find((panel) => panel.getAttribute('data-metric') === 'Acidity (pH)');
    expect(acidity).toHaveAttribute('data-flagged', '1');
    expect(screen.getByTestId('flag-marker-note')).toHaveTextContent(
      'Hollow circles are suspect points, hollow diamonds invalidated ones'
    );
    fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 100, clientY: 100 });
    await user.click(screen.getByRole('button', { name: 'Hover Acidity (pH)' }));
    expect((await screen.findByTestId('metric-hover-card')).lastElementChild).toHaveTextContent(
      'Bad: Acidity (pH)'
    );

    await user.click(screen.getByRole('checkbox', { name: /Show invalidated points/ }));
    await waitFor(() =>
      expect(screen.queryByTestId('diagnostic-quality-banner')).not.toBeInTheDocument()
    );
    expect(screen.queryByTestId('flag-marker-note')).not.toBeInTheDocument();
    expect(
      screen
        .getAllByTestId('metric-panel')
        .find((panel) => panel.getAttribute('data-metric') === 'Acidity (pH)')
    ).toHaveAttribute('data-flagged', '0');
  });

  // The label follows the response, not the checkbox, so a server that ignores or
  // clamps the request cannot leave the view claiming to show invalidated points.
  it('leaves the label off when the server answers with the default set', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(runData());
    await renderTab({ search: 'preset=process' });
    await screen.findAllByTestId('metric-panel');
    const user = userEvent.setup();

    await user.click(screen.getByRole('checkbox', { name: /Show invalidated points/ }));

    await waitFor(() =>
      expect(runsAPI.getData).toHaveBeenCalledWith(
        RUN_ID,
        expect.objectContaining({ quality: 'good,suspect,bad' }),
        expect.anything()
      )
    );
    expect(screen.queryByTestId('diagnostic-quality-banner')).not.toBeInTheDocument();
  });

  // The overlay marks flagged points, so no layout may hold the toggle off.
  it('asks for the diagnostic read in the overlay layout as well', async () => {
    vi.mocked(runsAPI.getData).mockImplementation((_runId, params) =>
      Promise.resolve(params?.quality === undefined ? runData() : diagnosticRunData())
    );
    await renderTab({ search: 'preset=process&layout=overlay' });
    await screen.findByTestId('run-overlay-chart');
    const toggle = screen.getByRole('checkbox', { name: /Show invalidated points/ });
    expect(toggle).not.toBeDisabled();
    expect(screen.queryByTestId('flag-marker-note')).not.toBeInTheDocument();

    await userEvent.click(toggle);

    expect(await screen.findByTestId('diagnostic-quality-banner')).toBeInTheDocument();
    expect(screen.getByTestId('flag-marker-note')).toHaveTextContent(
      'Hollow circles are suspect points, hollow diamonds invalidated ones'
    );
    expect(runsAPI.getData).toHaveBeenCalledWith(
      RUN_ID,
      expect.objectContaining({ quality: 'good,suspect,bad' }),
      expect.objectContaining({ signal: expect.anything() })
    );
  });

  it('keeps the diagnostic toggle reachable when every point is invalidated', async () => {
    vi.mocked(runsAPI.getData).mockImplementation((_runId, params) =>
      Promise.resolve(
        params?.quality === undefined
          ? runData({ unified_time: [], variables: [] })
          : diagnosticRunData()
      )
    );
    await renderTab();

    const toggle = await screen.findByRole('checkbox', {
      name: /Show invalidated points/,
    });
    expect(screen.getByTestId('run-data-empty-state')).toBeInTheDocument();

    await userEvent.click(toggle);

    expect(await screen.findByTestId('diagnostic-quality-banner')).toBeInTheDocument();
    expect(await screen.findAllByTestId('metric-panel')).not.toHaveLength(0);
  });
});

describe('DataTab controls', () => {
  it('a metric added by a new revision appears while a filtered and zoomed read is active', async () => {
    let resolveFiltered: (() => void) | undefined;
    let resolveManifest: (() => void) | undefined;
    let zoomed = false;
    vi.mocked(runsAPI.getData).mockImplementation((_runId, params) => {
      const response = runData(
        {
          data_revision: params?.rev ?? '0',
          variables: params?.rev === '0' ? [variables[0]] : [variables[0], variables[1]],
        },
        params
      );
      if (params?.rev === '0') {
        zoomed = params.start_hours === 2;
        return Promise.resolve(response);
      }
      return new Promise((resolve) => {
        if (params?.metrics) resolveFiltered = () => resolve(response);
        else resolveManifest = () => resolve(response);
      });
    });
    const view = await renderTab({ search: 'all=1' });
    await screen.findByRole('button', { name: 'Remove Acidity (pH)' });
    await userEvent.click(screen.getByRole('button', { name: 'Zoom Acidity (pH)' }));
    await waitFor(() => expect(zoomed).toBe(true));

    view.rerender(
      <DataTab
        runId={RUN_ID}
        runName="Test Run"
        catalogFingerprint={'a'.repeat(64)}
        dataRevision="1"
        hasGasSource={false}
      />
    );
    await waitFor(() => expect(resolveFiltered).toBeDefined());
    await act(async () => resolveFiltered?.());
    expect(screen.getByRole('button', { name: 'Remove Acidity (pH)' })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Remove Dissolved Oxygen' })
    ).not.toBeInTheDocument();
    await act(async () => resolveManifest?.());
    expect(
      await screen.findByRole('button', { name: 'Remove Dissolved Oxygen' })
    ).toBeInTheDocument();
  });

  it('a metric removed by a new revision stops being offered and requested', async () => {
    vi.mocked(runsAPI.getData).mockImplementation((_runId, params) =>
      Promise.resolve(
        runData(
          {
            data_revision: params?.rev ?? '0',
            variables: params?.rev === '0' ? [variables[0], variables[1]] : [variables[0]],
          },
          params
        )
      )
    );
    const view = await renderTab({ search: 'metrics=ph,do' });
    await screen.findByRole('button', { name: 'Remove Dissolved Oxygen' });

    view.rerender(
      <DataTab
        runId={RUN_ID}
        runName="Test Run"
        catalogFingerprint={'a'.repeat(64)}
        dataRevision="1"
        hasGasSource={false}
      />
    );
    await waitFor(() =>
      expect(
        screen.queryByRole('button', { name: 'Remove Dissolved Oxygen' })
      ).not.toBeInTheDocument()
    );
    await waitFor(() =>
      expect(runsAPI.getData).toHaveBeenLastCalledWith(
        RUN_ID,
        expect.objectContaining({ rev: '1', metrics: ['ph'] }),
        expect.anything()
      )
    );
  });

  it('debounces a bounded selected-metric read and keeps the last chart visible', async () => {
    vi.mocked(runsAPI.getData).mockImplementation((_runId, params) => {
      if (params?.start_hours !== undefined) return new Promise(() => undefined);
      return Promise.resolve(runData());
    });
    await renderTab({ search: 'preset=process' });
    await screen.findAllByTestId('metric-panel');
    const user = userEvent.setup();

    await user.click(screen.getByRole('button', { name: 'Zoom Acidity (pH)' }));

    await waitFor(() =>
      expect(runsAPI.getData).toHaveBeenCalledWith(
        RUN_ID,
        expect.objectContaining({
          rev: '0',
          metrics: ['ph', 'do', 'temperature', 'agitation', 'vessel_weight'],
          max_points: 1000,
          start_hours: 2,
          end_hours: 8,
        }),
        expect.objectContaining({ signal: expect.anything() })
      )
    );
    expect(screen.getAllByTestId('metric-panel')).toHaveLength(5);
    expect(screen.getByText('Updating the visible window…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reset zoom' })).toBeInTheDocument();
  });

  it('aborts an obsolete bounded read when the reader resets the window', async () => {
    let boundedSignal: AbortSignal | undefined;
    vi.mocked(runsAPI.getData).mockImplementation((_runId, params, config) => {
      if (params?.start_hours !== undefined) {
        boundedSignal = config?.signal ?? undefined;
        return new Promise(() => undefined);
      }
      return Promise.resolve(runData());
    });
    await renderTab({ search: 'preset=process' });
    await screen.findAllByTestId('metric-panel');

    await userEvent.click(screen.getByRole('button', { name: 'Zoom Acidity (pH)' }));
    await waitFor(() => expect(boundedSignal).toBeDefined());
    await userEvent.click(screen.getByRole('button', { name: 'Reset zoom' }));

    await waitFor(() => expect(boundedSignal?.aborted).toBe(true));
    expect(screen.getAllByTestId('metric-panel')).toHaveLength(5);
  });

  it('writes the preset to the URL and drops any hand-picked metrics', async () => {
    const { router } = await renderTab({ search: 'metrics=ph,do' });
    await screen.findAllByTestId('metric-panel');
    const user = userEvent.setup();

    await user.click(screen.getByRole('radio', { name: 'Process' }));

    await waitFor(() => expect(router.state.location.href).toBe(`/runs/${RUN_ID}?preset=process`));
    expect(router.history.length).toBe(1);
  });

  it('writes the plotted metrics when a chip is removed', async () => {
    const { router } = await renderTab({ search: 'preset=process' });
    await screen.findAllByTestId('metric-panel');
    const user = userEvent.setup();

    await user.click(screen.getByRole('button', { name: 'Remove Acidity (pH)' }));

    await waitFor(() =>
      expect(router.state.location.href).toBe(
        `/runs/${RUN_ID}?preset=process&metrics=do%2Ctemperature%2Cagitation%2Cvessel_weight`
      )
    );
    expect(router.history.length).toBe(1);
  });

  it('reads as Custom once the chips no longer match a preset', async () => {
    await renderTab({ search: 'preset=process&metrics=ph,do' });

    await screen.findAllByTestId('metric-panel');
    expect(screen.getByRole('radio', { name: 'Custom' })).toHaveAttribute('aria-checked', 'true');
  });

  it('keeps "show all" opt-in and off by default', async () => {
    await renderTab();
    await screen.findAllByTestId('metric-panel');

    const showAll = screen.getByRole('checkbox', { name: /Show all/ });
    expect(showAll).toHaveAttribute('aria-checked', 'false');
    expect(showAll.closest('div')).toHaveTextContent('Show all 6 metrics');
  });

  it('plots everything the run carries once "show all" is asked for', async () => {
    await renderTab({ search: 'all=1' });

    await screen.findAllByTestId('metric-panel');
    expect(panelMetrics()).toHaveLength(variables.length);
  });

  it('says how many it will plot when the run carries more than the cap', async () => {
    useWideRun();
    await renderTab();
    await screen.findAllByTestId('metric-panel');

    const showAll = screen.getByRole('checkbox', { name: /Show first/ });
    expect(showAll.closest('div')).toHaveTextContent('Show first 12 of 17 metrics');
    expect(screen.queryByText(/Show all/)).not.toBeInTheDocument();
  });

  it('plots the cap, and names the metrics it left out', async () => {
    useWideRun();
    await renderTab({ search: 'all=1' });

    await screen.findAllByTestId('metric-panel');
    expect(panelMetrics()).toHaveLength(12);
    expect(screen.getByTestId('metric-cap-note')).toHaveTextContent(
      'Plotting the first 12 metrics; 5 are not plotted — remove a chip and use Add metric to swap one in.'
    );
  });

  it('caps a hand-written ?metrics= list too, and says so', async () => {
    const codes = useWideRun();
    await renderTab({ search: `metrics=${codes.join(',')}` });

    await screen.findAllByTestId('metric-panel');
    expect(panelMetrics()).toHaveLength(12);
    expect(screen.getByTestId('metric-cap-note')).toHaveTextContent('5 are not plotted');
  });

  it('offers only the four presets while the chips match one', async () => {
    await renderTab();
    await screen.findAllByTestId('metric-panel');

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
    const { router } = await renderTab({ search: 'metrics=ph,do' });
    await screen.findAllByTestId('metric-panel');
    const custom = screen.getByRole('radio', { name: 'Custom' });
    expect(custom).toHaveAttribute('aria-checked', 'true');
    expect(custom).not.toBeDisabled();

    const writes = vi.fn();
    router.history.subscribe(writes);
    await userEvent.setup().click(custom);

    expect(writes).not.toHaveBeenCalled();
    expect(panelMetrics()).toEqual(['Acidity (pH)', 'Dissolved Oxygen']);
  });

  it('offers Clock time only when the run has a start to convert against', async () => {
    await renderTab();
    await screen.findAllByTestId('metric-panel');

    expect(screen.getByRole('radio', { name: 'Clock time' })).toBeDisabled();
  });

  it('hands the panels the x mode named in the URL', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({ origin_ts_utc: '2026-08-17T02:00:00Z', origin_kind: 'declared' })
    );
    await renderTab({ search: 'x=clock' });

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveAttribute('data-x-mode', 'clock');
  });
});

describe('DataTab overlay', () => {
  it('replaces the grid with one chart when the URL asks for it', async () => {
    await renderTab({ search: 'layout=overlay&preset=process' });

    expect(await screen.findByTestId('run-overlay-chart')).toHaveTextContent(
      'ph,do,temperature,agitation,vessel_weight'
    );
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
  });
});

describe('DataTab empty states', () => {
  it('explains an ingestion that mapped no columns instead of drawing an empty grid', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(runData({ unified_time: [], variables: [] }));
    await renderTab();

    expect(await screen.findByTestId('run-data-empty-state')).toBeInTheDocument();
    expect(screen.getByText(/produced no mapped columns/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Upload run data' })).toBeInTheDocument();
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
  });

  it.each(['completed', 'archived_by_worker'])(
    'refreshes when the running ingestion changes to %s',
    async (nextStatus) => {
      const job = (status: IngestionJobStatus) => ({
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
      const next = job('completed');
      Reflect.set(next.jobs[0], 'status', nextStatus);
      vi.mocked(ingestionsAPI.listForRun)
        .mockResolvedValueOnce(job('running'))
        .mockResolvedValue(next);
      vi.mocked(runsAPI.getData).mockResolvedValue(runData({ unified_time: [], variables: [] }));
      const onDataRevisionObserved = vi.fn();
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        await renderTab({ onDataRevisionObserved });

        const processing = await screen.findByTestId('run-data-processing-state');
        expect(processing).toHaveTextContent('Processing upload');
        expect(processing).toHaveTextContent('Running');
        expect(screen.queryByTestId('run-data-empty-state')).not.toBeInTheDocument();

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
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({
        samples: [],
        assay_results: [],
        sample_total: 0,
        assay_result_total: 0,
        events: [],
        phases: [],
        metric_definitions: [],
        unified_time: [],
        variables: [{ ...variables[0], times: [], values: [] }],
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
    await renderTab({ search: 'metrics=' });

    const empty = await screen.findByTestId('no-metrics-empty-state');
    expect(empty).toHaveTextContent('No metrics selected');
    expect(within(empty).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
  });
});

describe('DataTab assay overlay reads', () => {
  it('shows honest counts when the bounded overlay is incomplete', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({ sample_total: 5200, assay_result_total: 5100 })
    );
    await renderTab();

    expect(await screen.findByText(/The assay overlay is incomplete/)).toHaveTextContent(
      'Loaded 1 of 5100 results. Loaded 1 of 5200 samples.'
    );
  });

  it('ignores a superseded load', async () => {
    let resolveFirst: ((value: RunDataResponse) => void) | undefined;
    vi.mocked(runsAPI.getData)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveFirst = resolve;
          })
      )
      .mockResolvedValue(runData({ variables: [variables[5]] }));

    const view = await renderTab();
    view.rerender(
      <QueryClientProvider client={createTestQueryClient()}>
        <DataTab
          runName="Test Run"
          catalogFingerprint={'a'.repeat(64)}
          runId={RUN_ID}
          dataRevision="1"
          hasGasSource={false}
        />
      </QueryClientProvider>
    );

    await screen.findAllByTestId('metric-panel');
    resolveFirst?.(runData({ variables }));

    await waitFor(() => expect(panelMetrics()).toEqual(['Optical Density (600nm)']));
  });
});

describe('DataTab phase bands', () => {
  it('bands the production phase on every panel, and nothing else', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({ origin_ts_utc: '2026-01-01T00:00:00Z', origin_kind: 'declared' })
    );
    await renderTab({ search: 'preset=process' });

    const panels = await screen.findAllByTestId('metric-panel');
    for (const panel of panels) {
      expect(panel).toHaveAttribute('data-band', '4-12');
    }
    expect(screen.getByText(/Production band:/)).toBeInTheDocument();
  });

  it('draws no band for a run that declares no production phase', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({
        phases: [
          runPhaseFixture({
            id: 'p1',
            run_id: RUN_ID,
            phase_type: 'batch',
            start_time_hours: 0,
            end_time_hours: 12,
          }),
        ],
      })
    );
    await renderTab({ search: 'preset=process' });

    const panels = await screen.findAllByTestId('metric-panel');
    await waitFor(() => expect(panels[0]).toHaveAttribute('data-band', ''));
    expect(screen.queryByText(/Production band:/)).not.toBeInTheDocument();
  });
});

describe('DataTab loading state', () => {
  it('reserves the grid it is about to fill', async () => {
    vi.mocked(runsAPI.getData).mockReturnValue(new Promise(() => {}));
    await renderTab();

    expect(await screen.findByTestId('data-tab-skeleton')).toBeInTheDocument();
    expect(screen.getAllByTestId('metric-panel-skeleton')).toHaveLength(4);
  });
});

describe('DataTab y axis scale (#803)', () => {
  it('carries `log` from the URL to the panel it names, and to no other', async () => {
    await renderTab({ search: 'preset=process&log=ph' });

    await screen.findAllByTestId('metric-panel');
    const scales = new Map(
      screen
        .getAllByTestId('metric-panel')
        .map((panel) => [panel.getAttribute('data-metric'), panel.getAttribute('data-y-scale')])
    );

    expect(scales.get('Acidity (pH)')).toBe('log');
    expect(scales.get('Dissolved Oxygen')).toBe('linear');
  });

  it('writes the choice to the URL, keyed by metric code', async () => {
    const { router } = await renderTab({ search: 'preset=process' });
    await screen.findAllByTestId('metric-panel');

    await userEvent.setup().click(screen.getByRole('button', { name: 'Log Acidity (pH)' }));

    await waitFor(() =>
      expect(router.state.location.href).toBe(`/runs/${RUN_ID}?preset=process&log=ph`)
    );
    expect(router.history.length).toBe(1);
  });
});

describe('DataTab requested metric without a canonical unit (#1264)', () => {
  const withheldOd600: RunEligibilityExclusion = {
    run_id: '00000000-0000-4000-8000-000000001264',
    acquisition_id: '00000000-0000-4000-8000-000000000001',
    measurement_type_id: '00000000-0000-4000-8000-000000000002',
    variable_name: 'od_600',
    unit_id: null,
    unit: null,
    ineligibility_reason: 'canonical_unit_missing',
    count: 2,
  };
  const search = 'metrics=ph,od_600';

  beforeEach(() => {
    vi.mocked(runsAPI.getData).mockImplementation((_runId, params) =>
      Promise.resolve(
        runData({ assay_results: [], assay_eligibility_exclusions: [withheldOd600] }, params)
      )
    );
  });

  it('keeps the metric on the chip bar and says why its results are withheld', async () => {
    await renderTab({ search });

    const chip = await screen.findByTestId('unavailable-metric-chip');
    expect(chip).toHaveTextContent('Optical Density (600nm)not plotted');
    expect(screen.getByTestId('unavailable-metrics-notice')).toHaveTextContent(
      'Optical Density (600nm) is not plotted: 2 assay results withheld because the metric has no canonical unit. A platform admin assigns canonical units through the reviewed canonical-unit plan; there is no in-app setting.'
    );
    expect(panelMetrics()).toEqual(['Acidity (pH)']);
  });

  it('says no plottable metric is selected when every requested metric is withheld', async () => {
    vi.mocked(runsAPI.getData).mockImplementation(() =>
      Promise.resolve(
        runData({
          variables: [],
          assay_results: [],
          assay_eligibility_exclusions: [withheldOd600],
        })
      )
    );
    await renderTab({ search: 'metrics=od_600' });

    await screen.findByTestId('unavailable-metric-chip');
    expect(screen.getByTestId('no-metrics-empty-state')).toHaveTextContent(
      'No plottable metrics selected'
    );
    expect(screen.queryByTestId('run-data-empty-state')).not.toBeInTheDocument();
  });

  it('does not blame the catalogue for source observations stored without a canonical unit', async () => {
    vi.mocked(runsAPI.getData).mockImplementation((_runId, params) =>
      Promise.resolve(
        runData({ assay_results: [], eligibility_exclusions: [withheldOd600] }, params)
      )
    );
    await renderTab({ search });

    expect(await screen.findByTestId('unavailable-metrics-notice')).toHaveTextContent(
      'Optical Density (600nm) is not plotted: 2 results withheld; the notes below give each reason.'
    );
  });

  it('keeps the withheld count on the selected-metric read', async () => {
    await renderTab({ search });

    await waitFor(() =>
      expect(runsAPI.getData).toHaveBeenLastCalledWith(
        RUN_ID,
        expect.objectContaining({ metrics: ['ph', 'od_600'] }),
        expect.anything()
      )
    );
    expect(
      await screen.findByText('2 assay observations withheld before quality filtering')
    ).toBeInTheDocument();
  });

  it('keeps the unavailable metric requested when another chip is removed', async () => {
    const { router } = await renderTab({ search });
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Remove Acidity (pH)' }));

    await waitFor(() => expect(router.state.location.href).toBe(`/runs/${RUN_ID}?metrics=od_600`));
    expect(router.history.length).toBe(1);
  });

  it('drops the unavailable metric from the URL when its own chip is removed', async () => {
    const { router } = await renderTab({ search });
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Remove Optical Density (600nm)' }));

    await waitFor(() => expect(router.state.location.href).toBe(`/runs/${RUN_ID}?metrics=ph`));
    expect(router.history.length).toBe(1);
  });
});
