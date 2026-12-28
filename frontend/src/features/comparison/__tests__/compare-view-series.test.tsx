import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { CustomSeriesOption, LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createReceipt } from '@/__tests__/fixtures/artifact-test-fixtures';
import { derivedGas, GAS_SOURCE_MISSING } from '@/__tests__/fixtures/run-gas';
import { jsonResponse } from '@/__tests__/json-response';
import { chooseOption } from '@/__tests__/select-option';
import { buildMetricPanelOption } from '@/components/charts/metric-panel-option';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { decodeComparison } from '@/lib/api/endpoints/run-series';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import CompareView from '../compare-view';
import { cohortHoverRows, cohortPanels } from '../lib/compare-cohort';
import { assaySeries } from './compare-assay-fixtures';
import {
  charted,
  comparison,
  fakeTimerUser,
  mockCompareRuns,
  mockTreatments,
  RUN_A,
  RUN_B,
  renderView,
  series,
  session,
  settleChart,
  setupCompareView,
} from './compare-view-fixtures';

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: { create: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
vi.mock('@/features/boards/components/add-to-board', () => ({ AddToBoard: () => null }));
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

setupCompareView();

describe('Compare derived gas series', () => {
  const RUN_C = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
  afterEach(() => vi.unstubAllGlobals());

  it('overlays derived OUR for two runs and shows the third run’s gas source refusal', async () => {
    vi.mocked(runsAPI.compare).mockResolvedValue(
      comparison([series(RUN_A), series(RUN_B)], [RUN_A, RUN_B, RUN_C])
    );
    const fetchMock = vi.fn<typeof fetch>(async (url) => {
      const runId = new URL(String(url)).pathname.split('/').at(-2);
      if (runId === RUN_C) return jsonResponse(GAS_SOURCE_MISSING, { status: 422 });
      if (runId !== RUN_A && runId !== RUN_B) throw new Error(`Unexpected request to ${url}`);
      return jsonResponse({
        run_id: runId,
        series: [
          derivedGas('vessel_our', 'mol/h', runId === RUN_A ? 0.0586264 : 0.04),
          derivedGas('kla', '1/h', runId === RUN_A ? 368.67 : 250),
          {
            metric: 'vessel_our',
            unit: 'mol/h',
            origin: 'reported',
            points: [{ time_hours: 0, value: 9 }],
          },
        ],
      });
    });
    vi.stubGlobal('fetch', fetchMock);
    await renderView(<CompareView />, `runs=${RUN_A},${RUN_B},${RUN_C}`);
    await chooseOption(
      screen.getByLabelText('Off-gas series'),
      'OUR (whole vessel)',
      userEvent.setup()
    );

    const gas = await screen.findByRole('region', { name: 'Off-gas rates · Elapsed time' });
    expect(await within(gas).findByText('OUR · Derived')).toBeVisible();
    expect(within(gas).getByText('mol/h')).toBeVisible();
    const missing = within(gas).getByRole('listitem');
    expect(missing).toHaveTextContent('No series · run_c');
    expect(missing).toHaveTextContent('This run is missing a gas source declaration.');
    const plotted = charted.options.findLast((option) =>
      JSON.stringify(option).includes('run_a — OUR · Derived')
    );
    expect(plotted).toEqual(
      expect.objectContaining({
        series: [
          expect.objectContaining({
            name: 'run_a — OUR · Derived',
            data: [
              [0, 0.0586264],
              [6, 0.0586264],
              [12, 0.0586264],
            ],
          }),
          expect.objectContaining({
            name: 'run_b — OUR · Derived',
            data: [
              [0, 0.04],
              [6, 0.04],
              [12, 0.04],
            ],
          }),
        ],
      })
    );
    expect(fetchMock.mock.calls.map(([url]) => new URL(String(url)).pathname).sort()).toEqual([
      `/api/runs/${RUN_A}/gas-series`,
      `/api/runs/${RUN_B}/gas-series`,
      `/api/runs/${RUN_C}/gas-series`,
    ]);
    await chooseOption(
      screen.getByLabelText('Off-gas series'),
      'kLa (freshwater solubility at the calibration temperature and pressure)',
      userEvent.setup()
    );
    expect(
      await within(gas).findByText(
        'kLa (freshwater solubility at the calibration temperature and pressure) · Derived'
      )
    ).toBeVisible();
    expect(within(gas).getByText('1/h')).toBeVisible();
  });
});

describe('Compare treatment mean lines', () => {
  function plotted() {
    const option = charted.options.at(-1) as {
      series: (CustomSeriesOption | LineSeriesOption | ScatterSeriesOption)[];
    };
    return {
      means: option.series.filter((entry) => entry.type === 'line' && !entry.silent),
      bands: option.series.filter((entry) => entry.type === 'custom'),
      members: option.series.filter(
        (entry): entry is LineSeriesOption => entry.type === 'line' && !!entry.silent
      ),
    };
  }

  afterEach(() => vi.unstubAllGlobals());

  it('draws four means with SD bands and four summary rows for FP-510', async () => {
    const { search } = mockTreatments([3, 3, 3, 3]);
    await renderView(<CompareView />, search);
    const strip = await screen.findByTestId('treatment-strip');
    expect(within(strip).getAllByText('n = 3')).toHaveLength(4);
    expect(strip).toHaveTextContent('Run mean ± 1 SD');
    await screen.findByTestId('echarts');
    expect(plotted().means).toHaveLength(4);
    expect(plotted().bands).toHaveLength(4);
    expect(plotted().bands[0].data).toContainEqual([12, 4.6, 5.4]);
    const summary = await screen.findByRole('region', { name: 'Treatment summary' });
    expect(within(summary).getAllByRole('row', { name: /Setpoint \d 3/ })).toHaveLength(4);
    expect(runsAPI.compare).toHaveBeenCalledWith(
      expect.objectContaining({ group_by: 'treatment', max_points_per_series: 300 }),
      expect.anything()
    );
  });

  it('plots FP-101 as nine treatments and requests its 28 members on demand', async () => {
    const user = fakeTimerUser();
    session.role = 'technician';
    const { grouped, search } = mockTreatments([4, 4, 4, 4, 4, 2, 2, 2, 2]);
    grouped.series = grouped.runs.map(({ id }) =>
      series(id, {
        descriptor: { ...series(id).descriptor, metric_id: RUN_A, unit_id: null },
      })
    );
    const compare = mockCompareRuns.runsAPI.compare;
    const respond = compare.getMockImplementation()!;
    let active = 0;
    let peak = 0;
    compare.mockImplementation(async (request, options) => {
      active += 1;
      peak = Math.max(peak, active);
      try {
        return await respond(request, options);
      } finally {
        active -= 1;
      }
    });
    await renderView(<CompareView />, search);
    expect(
      within(await screen.findByTestId('treatment-strip')).getAllByTestId('cohort-chip')
    ).toHaveLength(9);
    expect(peak).toBeLessThanOrEqual(2);
    const requests = compare.mock.calls.map(([request]) => request);
    expect(
      requests
        .filter(({ group_by }) => group_by !== 'treatment')
        .map(({ run_ids }) => run_ids.length)
    ).toEqual([12, 12, 4]);
    expect(requests.at(-1)).toMatchObject({ group_by: 'treatment' });
    expect(requests.at(-1)?.run_ids).toHaveLength(28);
    expect(requests.at(-1)?.include_members).toBeFalsy();
    expect(plotted().means).toHaveLength(9);
    expect(plotted().bands).toHaveLength(9);
    expect(plotted().members).toHaveLength(0);
    const toggle = screen.getByRole('checkbox', { name: 'Individual runs' });
    const chart = await screen.findByTestId('echarts');
    await user.click(toggle);
    await waitFor(() => expect(plotted().members).toHaveLength(28));
    expect(chart).toBeInTheDocument();
    expect(compare.mock.lastCall?.[0]).toMatchObject({
      group_by: 'treatment',
      include_members: true,
    });
    await user.click(toggle);
    await settleChart();
    expect(plotted().members).toHaveLength(0);
    await user.click(toggle);
    expect(plotted().members).toHaveLength(28);
    expect(compare).toHaveBeenCalledTimes(5);
    const perRun = screen.getByRole('radio', { name: 'Per run' });
    expect(perRun).toBeDisabled();
    expect(perRun).toHaveAccessibleDescription('Per run and Clock time accept up to 12 runs.');
    const save = screen.getByRole('button', { name: 'Save as artifact' });
    expect(save).toBeDisabled();
    expect(save).toHaveAccessibleDescription('Saved selections accept up to 12 runs.');
    await user.click(screen.getByRole('combobox', { name: 'Time alignment' }));
    expect(screen.getByRole('option', { name: 'Clock time' })).toHaveAttribute(
      'aria-disabled',
      'true'
    );
  });

  it('saves a small treatment cohort as per-run evidence', async () => {
    session.role = 'technician';
    const { grouped, search } = mockTreatments([3]);
    grouped.series = grouped.runs.map(({ id }) => series(id));
    await renderView(<CompareView />, search);
    await screen.findByTestId('treatment-strip');
    expect(runsAPI.compare).toHaveBeenCalledWith(
      expect.objectContaining({ group_by: 'treatment', include_members: true }),
      expect.anything()
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save as artifact' }));
    expect(await screen.findByText(/Treatment grouping is not saved/)).toBeVisible();
  });

  it.each(['grid', 'overlay'])(
    'switches %s bands and toggles only contributing assay runs',
    async (view) => {
      const { grouped, search } = mockTreatments([4], { withAssay: true });
      const line = grouped.treatment_series!.find(({ panel_id }) => panel_id === 'glucose')!;
      line.min[0] = 3.64;
      line.max[0] = 4.36;
      grouped.assay_series = grouped.runs.map(({ id }) => {
        const assay = assaySeries(id);
        return {
          ...assay,
          variable_name: 'glucose',
          descriptor: { ...assay.descriptor, metric_id: RUN_B, unit_id: null },
        };
      });
      const wrongMethod = grouped.assay_series[0];
      grouped.assay_series.push({
        ...wrongMethod,
        descriptor: { ...wrongMethod.descriptor, method: 'other' },
      });
      await renderView(
        <CompareView />,
        `${search.split('&metrics=')[0]}&metrics=glucose&view=${view}`
      );
      await screen.findByTestId('echarts');
      expect(plotted().bands[0].data).toContainEqual([0, expect.closeTo(3.7), 4.5]);
      await userEvent.click(screen.getByRole('radio', { name: '95% CI' }));
      await screen.findByText('Run mean · 95% CI across runs');
      expect(plotted().bands[0].data).toContainEqual([
        0,
        expect.closeTo(3.106, 3),
        expect.closeTo(5.094, 3),
      ]);
      await userEvent.click(screen.getByRole('radio', { name: 'Range' }));
      await screen.findByText('Run mean · Range of runs');
      expect(plotted().bands[0].data).toContainEqual([0, 3.64, 4.36]);
      const toggle = screen.getByRole('checkbox', { name: 'Individual runs' });
      expect(toggle).not.toBeChecked();
      expect(plotted().members).toHaveLength(0);
      await userEvent.click(toggle);
      expect(plotted().members).toHaveLength(3);
      expect(plotted().means).toHaveLength(1);
      expect(plotted().members[0]).toMatchObject({
        data: [
          [0, 2],
          [24, 6],
        ],
        lineStyle: { width: 1 },
      });
      expect(plotted().members[0].lineStyle?.opacity).toBeLessThan(0.5);
      await userEvent.click(toggle);
      expect(plotted().members).toHaveLength(0);
      expect(plotted().bands).toHaveLength(1);
    }
  );

  it('labels a one-run treatment and refuses a shortened mean column', async () => {
    const { grouped, search } = mockTreatments([1]);
    const [line] = grouped.treatment_series ?? [];
    expect(() =>
      decodeComparison({ ...grouped, treatment_series: [{ ...line, mean: [4.1] }] })
    ).toThrow('mean must contain 2 points');
    await renderView(<CompareView />, search);
    expect(within(await screen.findByTestId('treatment-strip')).getByText('n = 1')).toBeVisible();
    expect(plotted().means).toHaveLength(1);
    expect(plotted().bands).toHaveLength(0);
  });

  it.each([
    ['grid', 'Glucose', /Run means for 1 treatment/],
    ['overlay', 'Overlay — one axis group', /metrics for 1 treatment/],
  ])('names treatments in the %s panel count and plot label', async (view, heading, label) => {
    const { search } = mockTreatments([3, 1], { withAssay: true });
    await renderView(
      <CompareView />,
      `${search.split('&metrics=')[0]}&metrics=glucose&view=${view}`
    );
    const panel = await screen.findByRole('region', { name: heading });
    expect(panel).toHaveTextContent('1 of 2 treatments');
    expect(within(panel).getByRole('img', { name: label })).toBeInTheDocument();
  });

  it('compares a cross-experiment reference and uses the confirmed home in Add runs', async () => {
    const { grouped, search } = mockTreatments([1, 2], { withReference: true });
    const fetchMock = vi.fn<typeof fetch>(async (url) =>
      String(url).endsWith('/treatments?limit=200&offset=0')
        ? jsonResponse({ treatments: grouped.treatments, total: 2, limit: 200, offset: 0 })
        : jsonResponse({ experiments: [], total: 0, limit: 200, offset: 0 })
    );
    vi.stubGlobal('fetch', fetchMock);
    await renderView(<CompareView />, search.replace('&group=treatment', ''));
    await waitFor(() =>
      expect(mockCompareRuns.runsAPI.compare).toHaveBeenCalledWith(
        expect.objectContaining({ group_by: 'run' }),
        expect.anything()
      )
    );
    const toggle = screen.getByRole('radio', { name: 'By treatment' });
    expect(toggle).toBeEnabled();
    await userEvent.click(toggle);
    const strip = within(await screen.findByTestId('treatment-strip'));
    expect(strip.getByText('n = 1')).toBeVisible();
    await userEvent.click(strip.getByRole('button', { name: 'Add runs' }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/api/experiments/00000000-0000-4000-8000-0000000000cd/treatments'),
        expect.anything()
      )
    );
  });

  it('shows the server reason for an unrelated treatment cohort', async () => {
    const { search } = mockTreatments([1, 2], { withReference: true });
    const message = 'Each run must be a home or current reference run of one experiment.';
    const compare = mockCompareRuns.runsAPI.compare;
    const respond = compare.getMockImplementation()!;
    compare.mockImplementation(async (request, options) => {
      if (request.group_by === 'treatment') {
        throw new APIError(422, 'Unprocessable Content', {
          detail: { code: 'comparison_treatment_experiments', message },
        });
      }
      return respond(request, options);
    });
    await renderView(<CompareView />, search);
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
  });

  it('shows two contributors for the missing assay and three for the channel in overlay', async () => {
    const { search } = mockTreatments([3, 1], { withAssay: true });
    await renderView(<CompareView />, `${search}&view=overlay`);
    const overlay = await screen.findByTestId('compare-overlay');
    vi.spyOn(overlay, 'getBoundingClientRect').mockReturnValue(
      DOMRect.fromRect({ x: 0, y: 0, width: 400, height: 320 })
    );
    fireEvent.mouseMove(overlay, { clientX: 60, clientY: 120 });
    const card = within(await screen.findByTestId('metric-hover-card'));
    expect(card.getByText(/mean ± 1 SD, n = 2 runs/)).toBeVisible();
    expect(card.getByText(/mean ± 1 SD, n = 3 runs/)).toBeVisible();
    expect(card.getByText('n = 1 run')).toBeVisible();
    expect(plotted().bands).toHaveLength(2);
    expect(within(screen.getByTestId('treatment-strip')).getByText('n = 3')).toBeVisible();
  });
});

describe('Compare assay series', () => {
  const methanol = assaySeries();
  const glycerol = assaySeries(RUN_A, {
    variable_name: 'glycerol_conc',
    variable_display_name: 'Glycerol',
    series_id: 'glycerol-assay',
  });
  const metrics = [methanol, glycerol].map((entry) => ({
    variable_name: entry.variable_name,
    variable_display_name: entry.variable_display_name,
    units: ['g/L'],
    run_ids: [RUN_A, RUN_B],
    measurement_category: 'offline_assay' as const,
  }));

  const methanolForSave = {
    ...methanol,
    descriptor: { ...methanol.descriptor, metric_id: '22222222-2222-4222-8222-222222222222' },
  };
  const methanolMetric = {
    variable_name: 'methanol_conc',
    variable_display_name: 'Methanol',
    units: ['g/L'],
    measurement_category: 'offline_assay' as const,
    run_ids: [RUN_A],
  };

  it('enables Metabolites and plots Methanol and Glycerol from assays', async () => {
    const user = fakeTimerUser();
    mockCompareRuns.runsAPI.compare.mockResolvedValue({
      ...comparison([]),
      metrics,
      assay_series: [methanol, glycerol],
    });
    await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&align=elapsed`);
    const metabolites = () => screen.getByRole('radio', { name: 'Metabolites' });
    await waitFor(() => expect(metabolites()).toBeEnabled());
    await user.click(metabolites());
    const grid = await screen.findByTestId('cohort-panel-grid');
    expect(await within(grid).findByText('Methanol')).toBeVisible();
    expect(await within(grid).findByText('Glycerol')).toBeVisible();
    const summary = screen.getByRole('region', { name: 'Cohort summary' });
    expect(within(summary).getByRole('columnheader', { name: /Final Methanol/ })).toBeVisible();
    expect(within(summary).getByRole('row', { name: /run_a.*6.*6/ })).toBeVisible();
  });

  it('names the run with unplaceable samples under induction alignment', async () => {
    const missing = assaySeries(RUN_B);
    mockCompareRuns.runsAPI.compare.mockResolvedValue({
      ...comparison([]),
      metrics,
      assay_series: [methanol],
      missing_series: [
        {
          run_id: RUN_B,
          variable_name: missing.variable_name,
          descriptor: missing.descriptor,
          reason: 'missing_absolute_timestamps',
        },
      ],
    });
    await renderView(
      <CompareView />,
      `runs=${RUN_A},${RUN_B}&align=induction&metrics=methanol_conc`
    );
    expect(
      await screen.findByText(
        'run_b: 1 series has samples with no absolute timestamp, so it is left off this axis.'
      )
    ).toBeVisible();
  });

  it('withholds each summary aggregation when a run has a channel and an assay for the metric', async () => {
    mockCompareRuns.runsAPI.compare.mockResolvedValue({
      ...comparison([
        series(RUN_A, { variable_name: 'methanol_conc', variable_display_name: 'Methanol' }),
      ]),
      metrics,
      assay_series: [methanol],
    });
    await renderView(
      <CompareView />,
      `runs=${RUN_A},${RUN_B}&align=elapsed&metrics=methanol_conc&cols=methanol_conc:last,methanol_conc:min,methanol_conc:max,methanol_conc:mean`
    );
    const grid = await screen.findByTestId('cohort-panel-grid');
    expect(within(grid).getByText('Methanol · assay')).toBeVisible();
    const summary = screen.getByRole('region', { name: 'Cohort summary' });
    expect(within(summary).getAllByText('2 series · withheld')).toHaveLength(4);
  });

  it('disables saving an assay-only comparison and explains why', async () => {
    session.role = 'technician';
    mockCompareRuns.runsAPI.compare.mockResolvedValue({
      ...comparison([]),
      metrics: [methanolMetric],
      assay_series: [methanolForSave],
    });
    await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&align=elapsed&metrics=methanol_conc`);

    const reason = await screen.findByText('Saved selections hold sensor channels only.');
    expect(reason).toBeVisible();
    const trigger = screen.getByRole('button', { name: 'Save as artifact' });
    expect(trigger).toBeDisabled();
    expect(trigger).toHaveAccessibleDescription('Saved selections hold sensor channels only.');
  });

  it('saves the plotted channel and names the omitted assay', async () => {
    const user = userEvent.setup();
    session.role = 'technician';
    const channel = comparison([series(RUN_A)]);
    mockCompareRuns.runsAPI.compare.mockResolvedValue({
      ...channel,
      metrics: [...channel.metrics, methanolMetric],
      assay_series: [methanolForSave],
    });
    vi.mocked(artifactsAPI.create).mockResolvedValue(createReceipt('artifact'));

    await renderView(
      <CompareView />,
      `runs=${RUN_A},${RUN_B}&align=elapsed&metrics=product_concentration,methanol_conc`
    );
    const trigger = screen.getByRole('button', { name: 'Save as artifact' });
    await waitFor(() => expect(trigger).toBeEnabled());
    await user.click(trigger);
    const dialog = within(await screen.findByRole('dialog', { name: 'Save as artifact' }));
    expect(
      dialog.getByText('The saved selection leaves out the Methanol assay series on run_a.')
    ).toBeVisible();
    const save = dialog.getByRole('button', { name: /^Save$/ });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);

    expect(artifactsAPI.create).toHaveBeenCalledWith(
      expect.objectContaining({
        query: expect.objectContaining({
          metric_ids: ['123e4567-e89b-42d3-a456-426614174003'],
          acquisition_ids: ['123e4567-e89b-42d3-a456-426614174001'],
        }),
      }),
      expect.any(String)
    );
  });

  it('renders one marker per sample without a connecting line', async () => {
    // The SVG fixture registers its own chart mock, so load it after the rendered Compare tests.
    const { metricPanelInput, renderMetricPanelSvg } = await import(
      '@/components/charts/__tests__/fixtures/metric-panel-svg'
    );
    const decoded = decodeComparison({ ...comparison([]), assay_series: [assaySeries()] });
    const [panel] = cohortPanels({
      comparison: decoded,
      metricCodes: ['methanol_conc'],
      runIds: [RUN_A],
      runNames: new Map([[RUN_A, 'Run A']]),
      runStyles: new Map(),
      units: 'strict',
      mode: 'relative',
    });
    const option = buildMetricPanelOption(
      metricPanelInput({
        metricName: panel.name,
        unit: panel.unit,
        events: [],
        productionBand: null,
        yDomain: panel.yDomain,
        series: panel.series.map((entry) => ({
          key: entry.seriesId,
          name: entry.seriesName,
          slot: entry.slot,
          dash: entry.dash,
          points: entry.points,
          gapSpans: entry.gapSpans,
          assayPoints: entry.assayPoints,
          flaggedPoints: entry.flaggedPoints,
        })),
      })
    );
    const svg = renderMetricPanelSvg(option);
    expect(svg.match(/<path[^>]+fill="blue"/g)).toHaveLength(2);
    expect(svg).not.toMatch(/<path d="[^"]+L[^"]*"[^>]+stroke="blue"/);
    expect(cohortHoverRows(panel, 0, (entry) => entry.seriesName)[0]?.observation).toBe(
      'First draw'
    );
  });

  it('rejects a response with a missing sample code before rendering', () => {
    expect(() =>
      decodeComparison({
        ...comparison([]),
        assay_series: [assaySeries(RUN_A, { sample_codes: ['S-1'] })],
      })
    ).toThrow('sample_codes must contain 2 points');
  });
});
