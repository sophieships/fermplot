import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { ReferenceRuns } from '../components/reference-runs';
import { charted, RUN_A, RUN_B, renderView, stubCompareApi } from './compare-view-fixtures';

vi.mock(
  'echarts-for-react/lib/core',
  async () => (await import('./compare-view-fixtures')).mockCompareChart
);

it('shows the local range, marks actual departures and switches to individual runs', async () => {
  const api = stubCompareApi();
  const user = userEvent.setup();
  api.on('get', '/api/reference-sets', [
    { id: 'starter', name: 'Starter runs', run_ids: [RUN_B, 'c', 'd'], archived: false },
  ]);
  api.on('get', '/api/reference-sets/{set_id}/runs/{run_id}', {
    names: { [RUN_A]: 'Current', [RUN_B]: 'Pilot B', c: 'Pilot C', d: 'Pilot D' },
    input_revisions: [RUN_A, RUN_B, 'c', 'd'].map((run_id) => ({ run_id, data_revision: '7' })),
    anchor: null,
    bands: [
      {
        panel: {
          metric_id: RUN_A,
          metric_code: 'biomass',
          unit_symbol: 'g/L',
          metric_version: 1,
          unit_id: null,
          basis: null,
          method: null,
          frame: 'run_relative',
          source_kind: 'timeseries',
        },
        hours: [0, 1, 2],
        n: [3, 3, 1],
        target: [1, 6, 9],
        median: [2, 3, null],
        low: [1, 2, null],
        high: [3, 4, null],
        individual: { [RUN_B]: [null, null, 5] },
        differences: { 1: 2 },
      },
    ],
  });
  await renderView(<ReferenceRuns runs={[{ id: RUN_A, name: 'Current' }]} />, undefined, 'viewer');
  await user.click(screen.getByRole('button', { name: 'Reference runs' }));
  await user.click(await screen.findByRole('combobox', { name: 'Reference set' }));
  await user.click(await screen.findByRole('option', { name: 'Starter runs' }));
  expect(
    await screen.findByRole('row', {
      name: /1 h.*Biomass.*2 g\/L above.*outside the range of these 3 runs/i,
    })
  ).toBeVisible();
  await waitFor(() =>
    expect(charted.options.at(-1)).toMatchObject({
      series: expect.arrayContaining([
        expect.objectContaining({ type: 'scatter', symbol: 'diamond', data: [[1, 6]] }),
        expect.objectContaining({
          type: 'custom',
          data: [
            [0, 1, 3],
            [1, 2, 4],
            [2, null, null],
          ],
        }),
      ]),
    })
  );
  fireEvent.change(screen.getByRole('slider'), { target: { value: '2' } });
  expect(screen.getByText(/2 h · 1 reference run · Range needs 3 runs/)).toBeVisible();
  expect(screen.getByText('Pilot B', { selector: 'span' })).toBeVisible();
});
