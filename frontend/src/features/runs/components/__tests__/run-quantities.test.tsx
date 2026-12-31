import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { QuantityRead, QuantitySeries } from '@/lib/api/endpoints/runs';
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
  event_tolerance_hours: 1,
};

const inputs = {
  data_revision: '3',
  series: [series],
  calculation_units: { '1': 'ratio', 'g/L/h': 'grams-per-hour' },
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
  } as const,
};

it('reviews a typed window with the plotted acquisition and quality before saving', async () => {
  const api = stubApiFetch();
  api.on('get', '/api/runs/{run_id}/quantities', []);
  api.on('get', '/api/runs/{run_id}/quantities/inputs', inputs);
  api.on('post', '/api/runs/{run_id}/quantities/preview', () => new Promise(() => {}));
  await renderApp(
    <RunQuantities runId={runId} dataRevision="3" catalogFingerprint={'a'.repeat(64)} canEdit />
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Add growth rate' }));
  expect(await screen.findByRole('img', { name: /window from 1 to 5 hours/ })).toBeVisible();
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

it('copies the two reviewed definitions and asks for a unitless ratio', async () => {
  const api = stubApiFetch();
  const named = (id: string, method: 'max:v1' | 'min:v1'): QuantityRead => ({
    id,
    name: id,
    state: 'succeeded',
    job_id: id,
    failure: null,
    selection: null,
    published: null,
    spec: {
      schema_version: 1,
      input: {
        metric_id: series.metric_id,
        source_kind: 'measurements',
        acquisition_selection: {
          policy: 'explicit_per_run:v1',
          bindings: [{ run_id: runId, acquisition_id: series.acquisition.id }],
        },
        assay_method: null,
      },
      selection: {
        window: { kind: 'all' },
        quality: ['good'],
        missing_policy: 'no_result_with_reason',
      },
      output: { unit_id: 'grams', dimensionless: false },
      calculation: { method, parameters: {} },
    },
  });
  api.on('get', '/api/runs/{run_id}/quantities', [named('Peak', 'max:v1'), named('Low', 'min:v1')]);
  api.on('get', '/api/runs/{run_id}/quantities/inputs', inputs);
  api.on('post', '/api/runs/{run_id}/quantities/preview', () => new Promise(() => {}));
  await renderApp(
    <RunQuantities runId={runId} dataRevision="3" catalogFingerprint={'a'.repeat(64)} canEdit />
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Add quantity' }));
  await user.selectOptions(await screen.findByLabelText('Copy a quantity definition'), 'Peak');
  await user.selectOptions(screen.getByLabelText('Calculation step'), 'ratio:v1');
  await user.selectOptions(screen.getByLabelText('Second quantity'), 'Low');
  await user.click(screen.getByRole('button', { name: 'Preview' }));
  await waitFor(() =>
    expect(api.lastRequest('post', '/api/runs/{run_id}/quantities/preview').body).toMatchObject({
      calculation: { method: 'max:v1' },
      formula: {
        operation: 'ratio:v1',
        left_name: 'Peak',
        right: { name: 'Low', method: 'min:v1' },
      },
      output: { unit_id: 'ratio' },
    })
  );
});

it('requires two exact hours for a two-point rate and chooses the hourly unit', async () => {
  const api = stubApiFetch();
  api.on('get', '/api/runs/{run_id}/quantities', []);
  api.on('get', '/api/runs/{run_id}/quantities/inputs', inputs);
  api.on('post', '/api/runs/{run_id}/quantities/preview', () => new Promise(() => {}));
  await renderApp(
    <RunQuantities runId={runId} dataRevision="3" catalogFingerprint={'a'.repeat(64)} canEdit />
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Add calculation' }));
  await user.selectOptions(await screen.findByLabelText('Calculation step'), 'two_point_rate:v1');
  expect(screen.getByRole('button', { name: 'Preview' })).toBeDisabled();
  await user.click(screen.getByRole('checkbox', { name: 'All readings' }));
  await user.click(screen.getByRole('button', { name: 'Preview' }));
  await waitFor(() =>
    expect(api.lastRequest('post', '/api/runs/{run_id}/quantities/preview').body).toMatchObject({
      selection: { window: { kind: 'interval', start_hours: 1, end_hours: 5 } },
      formula: { operation: 'two_point_rate:v1', input_unit_id: 'grams' },
      output: { unit_id: 'grams-per-hour' },
    })
  );
});
