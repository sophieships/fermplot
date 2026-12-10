import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createReceipt, kindsRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import { derivedGas, GAS_SOURCE_MISSING } from '@/__tests__/fixtures/run-gas';
import { jsonResponse } from '@/__tests__/json-response';
import { chooseOption } from '@/__tests__/select-option';
import { buildMetricPanelOption } from '@/components/charts/metric-panel-option';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { decodeComparison } from '@/lib/api/endpoints/run-series';
import { runsAPI } from '@/lib/api/endpoints/runs';
import CompareView from '../compare-view';
import { cohortHoverRows, cohortPanels } from '../lib/compare-cohort';
import { assaySeries } from './compare-assay-fixtures';
import {
  charted,
  comparison,
  fakeTimerUser,
  mockCompareRuns,
  RUN_A,
  RUN_B,
  renderView,
  series,
  session,
  setupCompareView,
} from './compare-view-fixtures';

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: { kinds: vi.fn(), create: vi.fn() },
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
    vi.mocked(artifactsAPI.kinds).mockResolvedValue(kindsRead());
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
      'async',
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
