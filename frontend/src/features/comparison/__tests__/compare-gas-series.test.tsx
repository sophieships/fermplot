import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { derivedGas, GAS_SOURCE_MISSING } from '@/__tests__/fixtures/run-gas';
import { jsonResponse } from '@/__tests__/json-response';
import { chooseOption } from '@/__tests__/select-option';
import { runsAPI } from '@/lib/api/endpoints/runs';
import CompareView from '../compare-view';
import {
  charted,
  comparison,
  RUN_A,
  RUN_B,
  renderView,
  series,
  setupCompareView,
} from './compare-view-fixtures';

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

const RUN_C = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
setupCompareView();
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
