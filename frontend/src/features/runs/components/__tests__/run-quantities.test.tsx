import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { QuantitySeries } from '@/lib/api/endpoints/runs';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import { RunQuantities } from '../run-quantities';
import { runId } from './analysis-tab-fixtures';

const series: QuantitySeries = {
  metric_id: 'dcw',
  name: 'Dry cell weight',
  species: 'biomass',
  quantity_kind: 'concentration',
  acquisition: fixtureDescriptor(runId).acquisition,
  unit_id: 'grams',
  unit: 'g/L',
  assay_method: null,
  log_rate: {
    fit: 'log_linear',
    input_basis: { unit_id: 'grams', dimensionless: false },
    output_unit_id: 'per-hour',
    rationale: 'Reviewed',
  },
  suggested: { kind: 'interval', start_hours: 1, end_hours: 5 },
  points: [
    [1, 1],
    [2, 2],
    [3, 4],
    [4, 8],
    [5, 16],
  ],
  reading_count: 5,
  limits: [],
  harvest_titer: false,
  event_tolerance_hours: 1,
  nonpositive_excluded: 0,
  budget_exceeded: false,
  starts_at_first_reading: true,
  od_valid_max: null,
};

async function openQuantities(inputs: QuantitySeries[]) {
  const api = stubApiFetch();
  api.on('get', '/api/runs/{run_id}/quantities', []);
  api.on('get', '/api/runs/{run_id}/quantities/inputs', {
    data_revision: '3',
    series: inputs,
    harvest_titer: {
      quantity: 'harvest_titer',
      label: 'Harvest titer',
      method: 'event_value:v1',
      window: {
        kind: 'event',
        event: { policy: 'unique_event_kind:v1', event_kind: 'final_harvest' },
      },
      selection: 'prior',
      tolerance_rule: 'event_value_tolerance_by_source:v1',
      source_kind: 'assay_results',
      titer_basis: 'concentration',
    },
  });
  api.on('post', '/api/runs/{run_id}/quantities/preview', () => new Promise(() => {}));
  await renderApp(
    <RunQuantities runId={runId} dataRevision="3" catalogFingerprint={'a'.repeat(64)} canEdit />
  );
  return { api, user: userEvent.setup() };
}

it.each([
  [true, /too long and noisy/],
  [false, /No exponential window found/],
] as const)(
  'distinguishes an exhausted search from a completed search (%s)',
  async (budget, message) => {
    const { user } = await openQuantities([
      { ...series, suggested: null, starts_at_first_reading: false, budget_exceeded: budget },
    ]);
    await user.click(await screen.findByRole('button', { name: 'Add growth rate' }));
    expect(await screen.findByText(message)).toBeVisible();
    expect(screen.getByRole('button', { name: 'Preview' })).toBeDisabled();
  }
);

it('asks before choosing between dry weight and optical density', async () => {
  const od = {
    ...series,
    metric_id: 'od',
    name: 'Optical density',
    quantity_kind: 'optical_density',
    species: null,
    od_valid_max: 2,
    nonpositive_excluded: 1,
  };
  const { user } = await openQuantities([series, od]);
  await user.click(await screen.findByRole('button', { name: 'Add growth rate' }));
  const select = await screen.findByRole('combobox', { name: 'Biomass series' });
  expect(select).toHaveValue('');
  await user.selectOptions(select, screen.getByRole('option', { name: /Optical density/ }));
  expect(await screen.findByText(/exceeds the declared maximum of 2/)).toBeVisible();
  expect(screen.getByText(/Nonpositive readings excluded from the search · 1/)).toBeVisible();
});

it('reviews a typed window with the plotted acquisition and quality before saving', async () => {
  const { api, user } = await openQuantities([series]);
  await user.click(await screen.findByRole('button', { name: 'Add growth rate' }));
  expect(await screen.findByRole('img', { name: /window from 1 to 5 hours/ })).toBeVisible();
  expect(screen.getByText(/may include lag/)).toBeVisible();
  const start = screen.getByLabelText('Start (h)');
  await user.clear(start);
  await user.type(start, '2');
  expect(screen.getByRole('img', { name: /window from 2 to 5 hours/ })).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Preview' }));
  await waitFor(() =>
    expect(api.lastRequest('post', '/api/runs/{run_id}/quantities/preview').body).toMatchObject({
      input: {
        metric_id: 'dcw',
        acquisition_selection: {
          policy: 'explicit_per_run:v1',
          bindings: [{ run_id: runId, acquisition_id: '123e4567-e89b-42d3-a456-426614174001' }],
        },
      },
      selection: { quality: ['good'], window: { kind: 'interval', start_hours: 2, end_hours: 5 } },
      calculation: { method: 'rate:v1', parameters: { fit: 'log_linear' } },
      output: { unit_id: 'per-hour' },
    })
  );
  expect(api.requestsTo('post', '/api/runs/{run_id}/quantities')).toHaveLength(0);
});

it('offers only a harvest product and shows the censored endpoint on its plot', async () => {
  const { user } = await openQuantities([
    { ...series, name: 'Glucose', species: 'glucose' },
    {
      ...series,
      metric_id: 'prod',
      name: 'Titer',
      species: 'ethanol',
      harvest_titer: true,
      reading_count: 6,
      limits: [[6, 0.1, 'left']],
    },
  ]);
  await user.click(await screen.findByRole('button', { name: 'Add quantity' }));
  expect(await screen.findByRole('img', { name: /Titer over time/ })).toBeVisible();
  expect(screen.queryByRole('option', { name: /Glucose/ })).not.toBeInTheDocument();
  expect(screen.getByText(/6 h · <0.1 g/)).toBeInTheDocument();
});
