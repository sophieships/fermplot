import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { captureDownloads } from '@/__tests__/downloads';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { RunScale } from '@/lib/api/endpoints/run-scale';
import CompareView from '../compare-view';
import { CompareScale } from '../components/compare-scale';
import { MeetingPicker } from '../components/meeting-picker';
import { comparisonSnapshot } from '../lib/comparison-provenance';
import {
  comparison,
  RUN_A,
  RUN_B,
  renderView,
  runSummary,
  stubCompareApi,
} from './compare-view-fixtures';

vi.mock(
  'echarts-for-react/lib/core',
  async () => (await import('./compare-view-fixtures')).mockCompareChart
);

it('compares saved equipment windows and sends the visible columns to Excel', async () => {
  const api = stubCompareApi();
  const downloads = captureDownloads();
  const user = userEvent.setup();
  api.on('get', '/api/runs/{run_id}/scale', ({ pathParams }): RunScale => {
    const bench = pathParams.run_id === RUN_A;
    return {
      data_revision: '0',
      catalog_fingerprint: 'a'.repeat(64),
      vessel_id: bench ? 'bench' : 'pilot',
      vessel_name: bench ? 'Bench vessel' : 'Pilot vessel',
      has_channels: true,
      window: { start_hours: 0, end_hours: bench ? 4 : 6 },
      suggested: null,
      points: [],
      reading_count: 0,
      assumptions: bench
        ? [
            'Water density 1,000 kg/m³',
            'Stated viscosity 3 cP',
            'Fixed working volume 2 L',
            'Turbulent · Independent impellers × 1 · Np 5 · Vendor sheet, p. 2',
            'Flow reference · NL/min 0°C 1 atm',
          ]
        : [
            'Measured density',
            'Water viscosity 1 cP',
            'Absolute pressure 1 atm',
            'Fixed working volume 200 L',
            'Turbulent · Independent impellers × 2 · Np 1.3 · Vendor sheet, p. 5',
            'Flow reference · NL/min 0°C 1 atm',
          ],
      warning: bench ? 'Minimum Re 8,000 · turbulent power assumes Re above 10,000' : null,
      means: [
        {
          metric: 'tip_speed',
          label: 'Tip speed',
          unit: 'm/s',
          value: bench ? 2.356 : 2.12,
          reason: null,
          repair: null,
          readings: 3,
          skipped: 0,
        },
        {
          metric: 'power_per_volume',
          label: 'Ungassed power per volume',
          unit: 'W/m³',
          value: bench ? 4104 : 1250,
          reason: null,
          repair: null,
          readings: 3,
          skipped: 0,
        },
        {
          metric: 'reynolds_number',
          label: 'Reynolds number',
          unit: '1',
          value: bench ? 15000 : 187000,
          reason: null,
          repair: null,
          readings: 3,
          skipped: 0,
        },
        {
          metric: 'vvm',
          label: 'Gas flow per volume',
          unit: 'vvm',
          value: bench ? 0.9375 : 0.8,
          reason: null,
          repair: null,
          readings: 3,
          skipped: 0,
        },
        {
          metric: 'superficial_gas_velocity',
          label: 'Superficial gas velocity',
          unit: 'm/s',
          value: bench ? null : 0.011,
          reason: bench ? 'Absolute vessel pressure missing' : null,
          repair: bench ? 'window' : null,
          readings: 3,
          skipped: 0,
        },
      ],
    };
  });
  api.on('post', '/api/runs/export.xlsx', new Response('book'));
  const { router } = await renderView(<CompareView />);
  await user.click(await screen.findByRole('button', { name: 'Equipment scale' }));
  expect(await screen.findByText('4104')).toBeVisible();
  expect(await screen.findByText('0–6')).toBeVisible();
  expect(screen.getByText('Absolute vessel pressure missing')).toBeVisible();
  expect(screen.getByRole('checkbox', { name: 'Reynolds number' })).toBeChecked();
  expect(screen.getByRole('columnheader', { name: 'Reynolds number' })).toBeVisible();
  expect(screen.getByText('15,000')).toBeVisible();
  expect(screen.getByText(/Water density.*impellers × 1 · Np 5/)).toBeVisible();
  expect(screen.getByText(/Measured density.*impellers × 2 · Np 1.3/)).toBeVisible();
  await user.click(screen.getByRole('checkbox', { name: /Tip speed/ }));
  expect(screen.queryByRole('columnheader', { name: /Tip speed/ })).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Download Excel' }));
  await waitFor(() => expect(downloads).toHaveLength(1));
  expect(api.requestsTo('post', '/api/runs/export.xlsx')[0].query.getAll('omit_scale')).toEqual([
    'tip_speed',
  ]);

  const snapshot = encodeURIComponent(JSON.stringify(comparisonSnapshot(comparison([]))));
  await act(() =>
    router.navigate({ href: `/analytics/compare?runs=${RUN_A},${RUN_B}&snapshot=${snapshot}` })
  );
  await waitFor(() => expect(screen.getByRole('button', { name: 'Download Excel' })).toBeEnabled());
  expect(screen.queryByRole('button', { name: 'Equipment scale' })).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Download Excel' }));
  await waitFor(() => expect(downloads).toHaveLength(2));
  expect(api.requestsTo('post', '/api/runs/export.xlsx')[1].query.getAll('omit_scale')).toEqual([]);
});

it.each([
  ['1', 'catalog'],
  ['0', 'changed'],
])('withholds equipment from another snapshot (%s, %s)', async (revision, catalog) => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  const reload = vi.fn();
  api.on('get', '/api/runs/{run_id}/scale', {
    data_revision: revision,
    catalog_fingerprint: catalog,
    vessel_id: 'pilot',
    vessel_name: 'New vessel',
    has_channels: true,
    window: { start_hours: 1, end_hours: 7 },
    suggested: null,
    points: [],
    reading_count: 0,
    assumptions: [],
    warning: null,
    means: [
      {
        metric: 'tip_speed',
        label: 'Tip speed',
        unit: 'm/s',
        value: 2,
        reason: null,
        repair: null,
        readings: 4,
        skipped: 0,
      },
    ],
  });
  api.on('get', '/api/runs/{run_id}/quantities', []);
  const runs = [runSummary(RUN_A, 'Run A')];
  await renderApp(
    <>
      <CompareScale runs={runs} catalog="catalog" reload={reload} />
      <MeetingPicker runs={runs} catalog="catalog" selected={[]} onSelect={vi.fn()} />
    </>
  );
  await user.click(screen.getByRole('button', { name: 'Equipment scale' }));
  await user.click(await screen.findByRole('button', { name: 'Refresh comparison' }));
  expect(reload).toHaveBeenCalledOnce();
  expect(await screen.findByRole('button', { name: /Some results unavailable/ })).toBeVisible();
  expect(screen.queryByRole('checkbox', { name: /Tip speed · Window mean/ })).toBeNull();
  expect(screen.queryByText('New vessel')).toBeNull();
  expect(screen.queryByText('1–7')).toBeNull();
});
