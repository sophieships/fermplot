import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const state = vi.hoisted(() => ({ search: '', replace: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: state.replace, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(state.search),
}));

// ECharts mounts on a canvas happy-dom cannot paint; the stub reports the data it was given.
vi.mock('@/components/charts/metric-panel', () => ({
  MetricPanel: ({
    chart,
    footnote,
    groupId,
    onZoomChange,
    onCursorChange,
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
    };
    footnote: string;
    groupId: string;
    onZoomChange?: (window: [number, number] | null) => void;
    onCursorChange?: (hours: number | null) => void;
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
    >
      {footnote}
      <button type="button" onClick={() => onZoomChange?.([2, 8])}>
        Zoom {chart.metricName}
      </button>
      <button type="button" onClick={() => onCursorChange?.(6)}>
        Hover {chart.metricName}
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

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { getData: vi.fn(), getPhases: vi.fn() },
}));
vi.mock('@/lib/api/endpoints/samples', () => ({
  samplesAPI: { listAllRun: vi.fn() },
  assayResultsAPI: { listAllRun: vi.fn() },
}));
vi.mock('@/lib/api/endpoints/metrics', () => ({ metricsAPI: { list: vi.fn() } }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

import { DataTab } from '@/features/runs/components/data-tab';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';

const RUN_ID = 'run-1';

const variables = [
  {
    series_id: 'ph',
    variable_name: 'ph',
    variable_display_name: 'Acidity (pH)',
    unit: null,
    times: [0, 6, 12],
    values: [7.1, 7, 6.9],
  },
  {
    series_id: 'do',
    variable_name: 'do',
    variable_display_name: 'Dissolved Oxygen',
    unit: '%',
    times: [0, 6, 12],
    values: [95, 60, 41],
  },
  {
    series_id: 'temperature',
    variable_name: 'temperature',
    variable_display_name: 'Temperature',
    unit: 'C',
    times: [0, 6, 12],
    values: [37, 37, 37],
  },
  {
    series_id: 'agitation',
    variable_name: 'agitation',
    variable_display_name: 'Agitation Rate',
    unit: 'RPM',
    times: [0, 6, 12],
    values: [95, 95, 135],
  },
  {
    series_id: 'vessel_weight',
    variable_name: 'vessel_weight',
    variable_display_name: 'Vessel Weight',
    unit: 'kg',
    times: [0, 6, 12],
    values: [1.7, 1.8, 1.9],
  },
  {
    series_id: 'od_600',
    variable_name: 'od_600',
    variable_display_name: 'Optical Density (600nm)',
    unit: null,
    times: [0, 12],
    values: [0.4, 8.2],
  },
  // Six-hourly and continuous, as the server reports every fixture series here.
].map((entry) => ({
  ...entry,
  qualities: entry.times.map(() => 'good'),
  median_interval_hours: 6,
  gap_after: entry.times.map(() => false),
}));

const catalog = [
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

const sample = { id: 'sample-1', sample_code: 'S-1', sample_time_hours: 6 };
const assayResult = {
  id: 'result-1',
  sample_id: 'sample-1',
  metric_code: 'od_600',
  metric_display_name: 'Optical Density (600nm)',
  value_numeric: 4.2,
  unit_symbol: null,
  canonical_value_numeric: null,
  canonical_unit_symbol: null,
  canonical_status: 'no_canonical_unit',
  quality: 'suspect',
};

function runData(overrides: Record<string, unknown> = {}) {
  return {
    run_id: RUN_ID,
    run_name: 'run_1001_clean',
    origin_ts_utc: null,
    origin_kind: null,
    unified_time: [0, 6, 12],
    variables: variables.map((entry) => ({ ...entry })),
    warnings: [],
    quality_filter: ['good', 'suspect'],
    quality_exclusions: [],
    ...overrides,
  };
}

// Five more than `MAX_PLOTTED_METRICS`.
const WIDE_METRIC_COUNT = 17;
const wideVariables = Array.from({ length: WIDE_METRIC_COUNT }, (_, index) => {
  const code = `m${String(index + 1).padStart(2, '0')}`;
  return {
    series_id: code,
    variable_name: code,
    variable_display_name: `Metric ${index + 1}`,
    unit: 'g/L',
    times: [0, 6, 12],
    values: [1, 2, 3],
    qualities: ['good', 'good', 'good'],
    median_interval_hours: 6,
    gap_after: [false, false, false],
  };
});

function useWideRun(): string[] {
  vi.mocked(runsAPI.getData).mockResolvedValue(runData({ variables: wideVariables }) as never);
  vi.mocked(metricsAPI.list).mockResolvedValue({
    metrics: wideVariables.map((variable) => ({
      code: variable.variable_name,
      display_name: variable.variable_display_name,
      measurement_category: 'process_variable',
    })),
    total: WIDE_METRIC_COUNT,
  } as never);
  return wideVariables.map((variable) => variable.variable_name);
}

function renderTab(props: Partial<Parameters<typeof DataTab>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <DataTab runId={RUN_ID} dataRevision="0" {...props} />
    </QueryClientProvider>
  );
}

function panelMetrics(): string[] {
  return screen
    .getAllByTestId('metric-panel')
    .map((panel) => panel.getAttribute('data-metric') ?? '');
}

beforeEach(() => {
  vi.clearAllMocks();
  state.search = '';
  vi.mocked(runsAPI.getData).mockResolvedValue(runData() as never);
  vi.mocked(runsAPI.getPhases).mockResolvedValue({
    run_id: RUN_ID,
    phases: [
      { id: 'p1', run_id: RUN_ID, phase_type: 'batch', start_time_hours: 0, end_time_hours: 4 },
      {
        id: 'p2',
        run_id: RUN_ID,
        phase_type: 'production',
        start_time_hours: 4,
        end_time_hours: 12,
      },
    ],
    total: 2,
  } as never);
  vi.mocked(metricsAPI.list).mockResolvedValue({
    metrics: catalog,
    total: catalog.length,
  } as never);
  vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
    items: [sample],
    total: 1,
    truncated: false,
  } as never);
  vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
    items: [assayResult],
    total: 1,
    truncated: false,
  } as never);
});

describe('DataTab default view', () => {
  it('opens on a preset rather than on every metric', async () => {
    renderTab();

    await screen.findAllByTestId('metric-panel');
    expect(panelMetrics()).toEqual(['Optical Density (600nm)']);
  });

  it('gives every panel the same x domain', async () => {
    state.search = 'preset=process';
    renderTab();

    const panels = await screen.findAllByTestId('metric-panel');
    for (const panel of panels) {
      expect(panel).toHaveAttribute('data-x-domain', '0-12');
    }
  });

  it('joins every panel into one linked group', async () => {
    state.search = 'preset=process';
    renderTab();

    const groups = new Set(
      (await screen.findAllByTestId('metric-panel')).map((panel) =>
        panel.getAttribute('data-group')
      )
    );

    expect(groups.size).toBe(1);
  });

  it('colours panels by plot order', async () => {
    state.search = 'preset=process';
    renderTab();

    const slots = (await screen.findAllByTestId('metric-panel')).map((panel) =>
      panel.getAttribute('data-slot-index')
    );

    expect(slots).toEqual(['0', '1', '2', '3', '4']);
  });

  it('shows one chip per plotted metric, with a way to remove it', async () => {
    state.search = 'preset=process';
    renderTab();

    await screen.findAllByTestId('metric-panel');
    expect(screen.getAllByTestId('metric-chip')).toHaveLength(5);
    expect(screen.getByRole('button', { name: 'Remove Acidity (pH)' })).toBeInTheDocument();
  });
});

describe('DataTab panel footnotes', () => {
  it('says what the server decimated, and that the extrema survived', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({
        variables: [{ ...variables[0], original_point_count: 50_000, downsampled: true }],
      }) as never
    );
    state.search = 'preset=process';
    renderTab();

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveTextContent('showing 3 of 50,000 points · extrema preserved');
  });

  it('claims nothing about decimation when the server did none', async () => {
    state.search = 'preset=process';
    renderTab();

    const panels = await screen.findAllByTestId('metric-panel');
    expect(panels[0]).toHaveTextContent('showing 3 points');
    expect(panels[0]).not.toHaveTextContent('extrema preserved');
  });

  it('says an offline metric was never downsampled', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({
        variables: [{ ...variables[5], times: [], values: [] }, variables[0]],
      }) as never
    );
    renderTab();

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveTextContent('showing 1 assay points · offline, no downsampling');
  });

  it('puts an offline result on the panel of the metric it measured', async () => {
    renderTab();

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveAttribute('data-metric', 'Optical Density (600nm)');
    expect(panel).toHaveAttribute('data-assays', '1');
  });

  it('keeps an unconvertible assay result off the panel and says so', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [
        {
          ...assayResult,
          unit_symbol: 'RPM',
          canonical_status: 'unconvertible',
        },
      ],
      total: 1,
      truncated: false,
    } as never);
    renderTab();

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveAttribute('data-assays', '0');
    const notice = screen.getByTestId('unit-resolution-notice');
    expect(notice).toHaveTextContent('od_600 (RPM)');
    expect(notice).toHaveTextContent('1 results');
  });

  it('keeps an unconverted result off a panel whose axis states another unit', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [{ ...assayResult, unit_symbol: 'mg/L' }],
      total: 1,
      truncated: false,
    } as never);
    renderTab();

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveAttribute('data-assays', '0');
    const notice = screen.getByTestId('unit-resolution-notice');
    expect(notice).toHaveTextContent('od_600 (mg/L)');
    expect(notice).toHaveTextContent('axis does not state');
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
      }) as never
    );
    renderTab();

    await screen.findByTestId('metric-panel');
    expect(screen.getByTestId('unit-resolution-notice')).toHaveTextContent(
      'Glucose (grams/L)'
    );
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
    state.search = 'preset=process';
    vi.mocked(runsAPI.getData).mockImplementation(
      (_runId, params) =>
        Promise.resolve(
          params?.quality === undefined ? runData() : diagnosticRunData()
        ) as never
    );
    renderTab();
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
  });

  // The tab wires the server's per-point qualities into the panel spec; with no test that
  // reads one back, `qualities: points.map(() => 'good')` passes the suite.
  it('names the server’s own quality for the hovered point', async () => {
    state.search = 'preset=process';
    vi.mocked(runsAPI.getData).mockImplementation(
      (_runId, params) =>
        Promise.resolve(
          params?.quality === undefined ? runData() : diagnosticRunData()
        ) as never
    );
    renderTab();
    await screen.findAllByTestId('metric-panel');
    const user = userEvent.setup();
    await user.click(screen.getByRole('checkbox', { name: /Show invalidated points/ }));
    await screen.findByTestId('diagnostic-quality-banner');

    fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 100, clientY: 100 });
    await user.click(screen.getByRole('button', { name: 'Hover Acidity (pH)' }));

    const card = await screen.findByTestId('metric-hover-card');
    expect(card.lastElementChild).toHaveTextContent('Bad: Acidity (pH)');
  });

  it('names the invalidated marker only while invalidated points are drawn', async () => {
    state.search = 'preset=process';
    vi.mocked(runsAPI.getData).mockImplementation(
      (_runId, params) =>
        Promise.resolve(
          params?.quality === undefined ? runData() : diagnosticRunData()
        ) as never
    );
    renderTab();
    await screen.findAllByTestId('metric-panel');
    const user = userEvent.setup();

    expect(screen.queryByTestId('flag-marker-note')).not.toBeInTheDocument();

    await user.click(screen.getByRole('checkbox', { name: /Show invalidated points/ }));

    expect(await screen.findByTestId('flag-marker-note')).toHaveTextContent(
      'Hollow circles are suspect points, hollow diamonds invalidated ones'
    );
  });

  it('returns to the default read when the reader turns the view off', async () => {
    state.search = 'preset=process';
    vi.mocked(runsAPI.getData).mockImplementation(
      (_runId, params) =>
        Promise.resolve(
          params?.quality === undefined ? runData() : diagnosticRunData()
        ) as never
    );
    renderTab();
    await screen.findAllByTestId('metric-panel');
    const user = userEvent.setup();
    const toggle = screen.getByRole('checkbox', { name: /Show invalidated points/ });

    await user.click(toggle);
    await screen.findByTestId('diagnostic-quality-banner');
    await user.click(toggle);

    await waitFor(() =>
      expect(screen.queryByTestId('diagnostic-quality-banner')).not.toBeInTheDocument()
    );
    const acidity = screen
      .getAllByTestId('metric-panel')
      .find((panel) => panel.getAttribute('data-metric') === 'Acidity (pH)');
    expect(acidity).toHaveAttribute('data-flagged', '0');
  });

  // The label follows the response, not the checkbox, so a server that ignores or
  // clamps the request cannot leave the view claiming to show invalidated points.
  it('leaves the label off when the server answers with the default set', async () => {
    state.search = 'preset=process';
    vi.mocked(runsAPI.getData).mockResolvedValue(runData() as never);
    renderTab();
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
    state.search = 'preset=process&layout=overlay';
    vi.mocked(runsAPI.getData).mockImplementation(
      (_runId, params) =>
        Promise.resolve(
          params?.quality === undefined ? runData() : diagnosticRunData()
        ) as never
    );
    renderTab();
    await screen.findByTestId('run-overlay-chart');
    const toggle = screen.getByRole('checkbox', { name: /Show invalidated points/ });
    expect(toggle).not.toBeDisabled();

    await userEvent.click(toggle);

    expect(await screen.findByTestId('diagnostic-quality-banner')).toBeInTheDocument();
    expect(runsAPI.getData).toHaveBeenCalledWith(
      RUN_ID,
      expect.objectContaining({ quality: 'good,suspect,bad' }),
      expect.objectContaining({ signal: expect.anything() })
    );
  });

  // The note is the only place the hollow symbols are read; gated on the panel layout, the
  // overlay draws circles and diamonds with nothing to name them.
  it('names the markers in the overlay layout too', async () => {
    state.search = 'preset=process&layout=overlay';
    vi.mocked(runsAPI.getData).mockImplementation(
      (_runId, params) =>
        Promise.resolve(
          params?.quality === undefined ? runData() : diagnosticRunData()
        ) as never
    );
    renderTab();
    await screen.findByTestId('run-overlay-chart');

    await userEvent.click(screen.getByRole('checkbox', { name: /Show invalidated points/ }));

    expect(await screen.findByTestId('flag-marker-note')).toHaveTextContent(
      'Hollow circles are suspect points, hollow diamonds invalidated ones'
    );
  });

  it('keeps the diagnostic toggle reachable when every point is invalidated', async () => {
    vi.mocked(runsAPI.getData).mockImplementation(
      (_runId, params) =>
        Promise.resolve(
          params?.quality === undefined
            ? runData({ unified_time: [], variables: [] })
            : diagnosticRunData()
        ) as never
    );
    renderTab();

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
  it('debounces a bounded selected-metric read and keeps the last chart visible', async () => {
    state.search = 'preset=process';
    vi.mocked(runsAPI.getData).mockImplementation((_runId, params) => {
      if (params?.start_hours !== undefined) return new Promise(() => undefined) as never;
      return Promise.resolve(runData()) as never;
    });
    renderTab();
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
    state.search = 'preset=process';
    let boundedSignal: AbortSignal | undefined;
    vi.mocked(runsAPI.getData).mockImplementation((_runId, params, config) => {
      if (params?.start_hours !== undefined) {
        boundedSignal = config?.signal ?? undefined;
        return new Promise(() => undefined) as never;
      }
      return Promise.resolve(runData()) as never;
    });
    renderTab();
    await screen.findAllByTestId('metric-panel');

    await userEvent.click(screen.getByRole('button', { name: 'Zoom Acidity (pH)' }));
    await waitFor(() => expect(boundedSignal).toBeDefined());
    await userEvent.click(screen.getByRole('button', { name: 'Reset zoom' }));

    await waitFor(() => expect(boundedSignal?.aborted).toBe(true));
    expect(screen.getAllByTestId('metric-panel')).toHaveLength(5);
  });

  it('writes the preset to the URL and drops any hand-picked metrics', async () => {
    renderTab();
    await screen.findAllByTestId('metric-panel');
    const user = userEvent.setup();

    await user.click(screen.getByRole('radio', { name: 'Process' }));

    await waitFor(() =>
      expect(state.replace).toHaveBeenCalledWith(`/runs/${RUN_ID}?preset=process`)
    );
  });

  it('writes the plotted metrics when a chip is removed', async () => {
    state.search = 'preset=process';
    renderTab();
    await screen.findAllByTestId('metric-panel');
    const user = userEvent.setup();

    await user.click(screen.getByRole('button', { name: 'Remove Acidity (pH)' }));

    await waitFor(() =>
      expect(state.replace).toHaveBeenCalledWith(
        `/runs/${RUN_ID}?preset=process&metrics=do%2Ctemperature%2Cagitation%2Cvessel_weight`
      )
    );
  });

  it('reads as Custom once the chips no longer match a preset', async () => {
    state.search = 'preset=process&metrics=ph,do';
    renderTab();

    await screen.findAllByTestId('metric-panel');
    expect(screen.getByRole('radio', { name: 'Custom' })).toHaveAttribute('aria-checked', 'true');
  });

  it('keeps "show all" opt-in and off by default', async () => {
    renderTab();
    await screen.findAllByTestId('metric-panel');

    const showAll = screen.getByRole('checkbox', { name: /Show all/ });
    expect(showAll).toHaveAttribute('aria-checked', 'false');
    expect(showAll.closest('div')).toHaveTextContent('Show all 6 metrics');
  });

  it('plots everything the run carries once "show all" is asked for', async () => {
    state.search = 'all=1';
    renderTab();

    await screen.findAllByTestId('metric-panel');
    expect(panelMetrics()).toHaveLength(variables.length);
  });

  it('says how many it will plot when the run carries more than the cap', async () => {
    useWideRun();
    renderTab();
    await screen.findAllByTestId('metric-panel');

    const showAll = screen.getByRole('checkbox', { name: /Show first/ });
    expect(showAll.closest('div')).toHaveTextContent('Show first 12 of 17 metrics');
    expect(screen.queryByText(/Show all/)).not.toBeInTheDocument();
  });

  it('plots the cap, and names the metrics it left out', async () => {
    useWideRun();
    state.search = 'all=1';
    renderTab();

    await screen.findAllByTestId('metric-panel');
    expect(panelMetrics()).toHaveLength(12);
    expect(screen.getByTestId('metric-cap-note')).toHaveTextContent(
      'Plotting the first 12 metrics; 5 are not plotted — remove a chip and use Add metric to swap one in.'
    );
  });

  it('caps a hand-written ?metrics= list too, and says so', async () => {
    const codes = useWideRun();
    state.search = `metrics=${codes.join(',')}`;
    renderTab();

    await screen.findAllByTestId('metric-panel');
    expect(panelMetrics()).toHaveLength(12);
    expect(screen.getByTestId('metric-cap-note')).toHaveTextContent('5 are not plotted');
  });

  it('says nothing about a cap that did not bite', async () => {
    renderTab();
    await screen.findAllByTestId('metric-panel');

    expect(screen.queryByTestId('metric-cap-note')).not.toBeInTheDocument();
  });

  it('offers Custom as a reading, never as a destination', async () => {
    renderTab();
    await screen.findAllByTestId('metric-panel');

    expect(screen.getByRole('radio', { name: 'Custom' })).toBeDisabled();
  });

  it('leaves Custom selectable-looking, and inert, once the chips are hand-picked', async () => {
    state.search = 'metrics=ph,do';
    renderTab();
    await screen.findAllByTestId('metric-panel');
    const custom = screen.getByRole('radio', { name: 'Custom' });
    expect(custom).toHaveAttribute('aria-checked', 'true');
    expect(custom).not.toBeDisabled();

    state.replace.mockClear();
    await userEvent.setup().click(custom);

    expect(state.replace).not.toHaveBeenCalled();
    expect(panelMetrics()).toEqual(['Acidity (pH)', 'Dissolved Oxygen']);
  });

  it('offers Clock time only when the run has a start to convert against', async () => {
    renderTab();
    await screen.findAllByTestId('metric-panel');

    expect(screen.getByRole('radio', { name: 'Clock time' })).toBeDisabled();
  });

  it('hands the panels the x mode named in the URL', async () => {
    state.search = 'x=clock';
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({ origin_ts_utc: '2026-08-17T02:00:00Z', origin_kind: 'declared' }) as never
    );
    renderTab();

    const panel = await screen.findByTestId('metric-panel');
    expect(panel).toHaveAttribute('data-x-mode', 'clock');
  });
});

describe('DataTab overlay', () => {
  it('is the exception, not the default', async () => {
    renderTab();

    await screen.findAllByTestId('metric-panel');
    expect(screen.queryByTestId('run-overlay-chart')).not.toBeInTheDocument();
  });

  it('replaces the grid with one chart when the URL asks for it', async () => {
    state.search = 'layout=overlay&preset=process';
    renderTab();

    expect(await screen.findByTestId('run-overlay-chart')).toHaveTextContent(
      'ph,do,temperature,agitation,vessel_weight'
    );
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
  });
});

describe('DataTab empty states', () => {
  it('explains an ingestion that mapped no columns instead of drawing an empty grid', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({ unified_time: [], variables: [] }) as never
    );
    renderTab();

    expect(await screen.findByTestId('run-data-empty-state')).toBeInTheDocument();
    expect(screen.getByText(/produced no mapped columns/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Upload run data' })).toBeInTheDocument();
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
  });

  it('explains mapped columns that carried no plottable point', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue(
      runData({
        unified_time: [],
        variables: [{ ...variables[0], times: [], values: [] }],
      }) as never
    );
    renderTab();

    expect(await screen.findByTestId('run-data-empty-state')).toBeInTheDocument();
    expect(screen.getByText(/no measurement rows carrying a numeric value/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Review column mapping' })).toHaveAttribute(
      'href',
      `/runs/${RUN_ID}?tab=mappings`
    );
  });

  it('uses the page’s empty state when every chip has been removed', async () => {
    state.search = 'metrics=';
    renderTab();

    const empty = await screen.findByTestId('no-metrics-empty-state');
    expect(empty).toHaveTextContent('No metrics selected');
    expect(empty).toHaveTextContent('Add a metric from the chip bar above to plot it.');
    expect(within(empty).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
  });
});

describe('DataTab assay overlay reads', () => {
  it('shows honest counts when the bounded overlay is incomplete', async () => {
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: [sample],
      total: 5200,
      truncated: true,
    } as never);
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [assayResult],
      total: 5100,
      truncated: true,
    } as never);
    renderTab();

    expect(await screen.findByText(/The assay overlay is incomplete/)).toHaveTextContent(
      'Loaded 1 of 5100 results. Loaded 1 of 5200 samples.'
    );
  });

  it('keeps the curves when a paginated overlay request fails', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockRejectedValue(new Error('page 3 failed'));
    state.search = 'preset=process';
    renderTab();

    await screen.findAllByTestId('metric-panel');
    expect(screen.getByText(/Assay results could not be loaded/)).toBeInTheDocument();
    expect(panelMetrics()).toHaveLength(5);
  });

  it('ignores a superseded load', async () => {
    let resolveFirst: ((value: unknown) => void) | undefined;
    vi.mocked(runsAPI.getData)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveFirst = resolve;
          }) as never
      )
      .mockResolvedValue(runData({ variables: [variables[5]] }) as never);

    const view = renderTab();
    view.rerender(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <DataTab runId={RUN_ID} dataRevision="1" />
      </QueryClientProvider>
    );

    await screen.findAllByTestId('metric-panel');
    resolveFirst?.(runData({ variables }));

    await waitFor(() => expect(panelMetrics()).toEqual(['Optical Density (600nm)']));
  });
});

describe('DataTab grid footnote', () => {
  it('states the shared axis and what the marks mean', async () => {
    state.search = 'preset=process';
    renderTab();

    await screen.findAllByTestId('metric-panel');
    const footnote = screen.getByText(/Shared x-axis/);
    expect(within(footnote.parentElement as HTMLElement).getByText(/0–12 h/)).toBeInTheDocument();
  });
});

describe('DataTab phase bands', () => {
  it('bands the production phase on every panel, and nothing else', async () => {
    state.search = 'preset=process';
    renderTab();

    const panels = await screen.findAllByTestId('metric-panel');
    for (const panel of panels) {
      expect(panel).toHaveAttribute('data-band', '4-12');
    }
  });

  it('names the band in the grid footnote', async () => {
    state.search = 'preset=process';
    renderTab();

    await screen.findAllByTestId('metric-panel');
    expect(screen.getByText(/Band: production/)).toBeInTheDocument();
  });

  it('draws no band for a run that declares no production phase', async () => {
    vi.mocked(runsAPI.getPhases).mockResolvedValue({
      run_id: RUN_ID,
      phases: [
        { id: 'p1', run_id: RUN_ID, phase_type: 'batch', start_time_hours: 0, end_time_hours: 12 },
      ],
      total: 1,
    } as never);
    state.search = 'preset=process';
    renderTab();

    const panels = await screen.findAllByTestId('metric-panel');
    await waitFor(() => expect(panels[0]).toHaveAttribute('data-band', ''));
    expect(screen.queryByText(/Band: production/)).not.toBeInTheDocument();
  });

  it('keeps the panels when the phases cannot be read', async () => {
    vi.mocked(runsAPI.getPhases).mockRejectedValue(new Error('nope'));
    state.search = 'preset=process';
    renderTab();

    expect(await screen.findAllByTestId('metric-panel')).toHaveLength(5);
    expect(screen.queryByText(/Band: production/)).not.toBeInTheDocument();
  });
});

describe('DataTab loading state', () => {
  it('reserves the grid it is about to fill', async () => {
    vi.mocked(runsAPI.getData).mockReturnValue(new Promise(() => {}) as never);
    renderTab();

    expect(await screen.findByTestId('data-tab-skeleton')).toBeInTheDocument();
    expect(screen.getAllByTestId('metric-panel-skeleton')).toHaveLength(4);
  });
});
