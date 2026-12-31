import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { balanceResult } from '@/__tests__/fixtures/response';
import { renderApp } from '@/__tests__/test-app';
import { QuantityResult } from '@/components/quantity-result';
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
  limits: [],
  harvest_titer: false,
  event_tolerance_hours: 1,
  nonpositive_excluded: 0,
  budget_exceeded: false,
  starts_at_first_reading: true,
  od_valid_max: null,
};

const previewButton = () => screen.getByRole('button', { name: 'Preview' });

async function openQuantities(inputs: QuantitySeries[], rows: QuantityRead[] = []) {
  const api = stubApiFetch();
  api.on('get', '/api/runs/{run_id}/quantities', rows);
  api.on('get', '/api/runs/{run_id}/phases', { run_id: runId, phases: [], total: 0 });
  api.on('get', '/api/runs/{run_id}/quantities/inputs', {
    data_revision: '3',
    inoculation_hours: 0,
    series: inputs,
    calculation_units: {
      '1': 'ratio',
      'g/L/h': 'grams-per-hour',
      '%': 'percent',
      '10^6 cell day/mL': 'cell-days',
    },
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
    expect(previewButton()).toBeDisabled();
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
  await user.click(previewButton());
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

it('proposes distinct product and substrate series and requires a reviewed gap', async () => {
  const { api, user } = await openQuantities([
    series,
    { ...series, metric_id: 'product', name: 'Product', species: 'product' },
    {
      ...series,
      metric_id: 'glucose',
      name: 'Glucose',
      species: 'glucose',
      limits: [[6, 0.1, 'left']],
      reading_count: 6,
    },
    {
      ...series,
      metric_id: 'feed',
      name: 'Glucose feed',
      species: 'glucose',
      quantity_kind: 'cumulative_amount_delivered',
      unit: 'g',
    },
    {
      ...series,
      metric_id: 'samples',
      name: 'Sample counter',
      species: null,
      quantity_kind: 'cumulative_volume_withdrawn',
      unit: 'L',
    },
  ]);
  await user.click(await screen.findByRole('button', { name: 'Add quantity' }));
  await user.selectOptions(await screen.findByRole('combobox', { name: 'Quantity' }), 'yield:v1');
  expect(screen.getByRole('img', { name: /Glucose over time/ })).toBeVisible();
  expect(screen.getByText(/6 h · <0.1 g/)).toBeInTheDocument();
  await user.click(screen.getByLabelText('All readings'));
  const end = screen.getByLabelText('End (h)');
  await user.clear(end);
  await user.type(end, '4');
  expect(screen.getAllByRole('img', { name: /window from 1 to 4 hours/ })).toHaveLength(2);
  await user.click(screen.getByLabelText('All readings'));
  expect(previewButton()).toBeDisabled();
  await user.type(screen.getByLabelText('Maximum gap (h)'), '4');
  expect(previewButton()).toBeDisabled();
  await user.selectOptions(
    screen.getByLabelText('Consumed delivered'),
    screen.getByRole('option', { name: /Glucose feed/ })
  );
  expect(previewButton()).toBeDisabled();
  await user.selectOptions(
    screen.getByLabelText('Sampled volume'),
    screen.getByRole('option', { name: /Sample counter/ })
  );
  await user.click(previewButton());
  await waitFor(() =>
    expect(api.lastRequest('post', '/api/runs/{run_id}/quantities/preview').body).toMatchObject({
      schema_version: 2,
      inputs: {
        formed_concentration: { metric_id: 'product' },
        consumed_concentration: { metric_id: 'glucose' },
        consumed_delivered: { metric_id: 'feed' },
        sampled_volume: { metric_id: 'samples' },
      },
      selection: { quality: ['good'], window: { kind: 'all' } },
      calculation: { method: 'yield:v1', parameters: { max_bracket_gap_hours: 4 } },
    })
  );
});

const named = (
  id: string,
  method: 'max:v1' | 'min:v1'
): QuantityRead & { spec: Extract<QuantityRead['spec'], { schema_version: 1 }> } => ({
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

it('copies the two reviewed definitions and asks for a unitless ratio', async () => {
  const { api, user } = await openQuantities(
    [series],
    [named('Peak', 'max:v1'), named('Low', 'min:v1')]
  );
  await user.click(await screen.findByRole('button', { name: 'Add quantity' }));
  await user.selectOptions(await screen.findByLabelText('Copy a quantity definition'), 'Peak');
  await user.selectOptions(screen.getByLabelText('Calculation step'), 'ratio:v1');
  await user.selectOptions(screen.getByLabelText('Second quantity'), 'Low');
  await user.click(previewButton());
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
  const { api, user } = await openQuantities([series]);
  await user.click(await screen.findByRole('button', { name: 'Add calculation' }));
  await user.selectOptions(await screen.findByLabelText('Calculation step'), 'two_point_rate:v1');
  expect(previewButton()).toBeDisabled();
  await user.click(screen.getByRole('checkbox', { name: 'All readings' }));
  await user.click(previewButton());
  await waitFor(() =>
    expect(api.lastRequest('post', '/api/runs/{run_id}/quantities/preview').body).toMatchObject({
      selection: { window: { kind: 'interval', start_hours: 1, end_hours: 5 } },
      formula: { operation: 'two_point_rate:v1', input_unit_id: 'grams' },
      output: { unit_id: 'grams-per-hour' },
    })
  );
});

it('clears a saved conversion and its name when switching series', async () => {
  const api = stubApiFetch();
  const q = named('Dry conversion', 'max:v1');
  q.spec.formula = {
    operation: 'scale:v1',
    input_unit_id: 'grams',
    left_name: 'Dry biomass',
    factor: 2,
    factor_unit: '1',
  };
  api.on('get', '/api/runs/{run_id}/quantities', [q]);
  api.on('get', '/api/runs/{run_id}/phases', { run_id: runId, phases: [], total: 0 });
  api.on('get', '/api/runs/{run_id}/quantities/inputs', {
    data_revision: '3',
    inoculation_hours: 0,
    series: [series, { ...series, metric_id: 'glucose', name: 'Glucose' }],
    calculation_units: {},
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
  await renderApp(
    <RunQuantities runId={runId} dataRevision="3" catalogFingerprint={'a'.repeat(64)} canEdit />
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Edit' }));
  expect(await screen.findByLabelText('Factor')).toHaveValue(2);
  await user.selectOptions(
    screen.getByLabelText('Series'),
    screen.getByRole('option', { name: /Glucose/ })
  );
  expect(screen.queryByLabelText('Factor')).toBeNull();
  expect(screen.getByLabelText('Name')).not.toHaveValue('Dry conversion');
});

it('shows both summaries and their windows without a spurious unit after a ratio', async () => {
  const { spec } = named('Peak', 'max:v1');
  spec.formula = {
    operation: 'ratio:v1',
    input_unit_id: 'grams',
    left_name: 'Peak',
    right: {
      name: 'Reference',
      input: spec.input,
      method: 'min:v1',
      quality: ['good'],
      window: { kind: 'interval', start_hours: 1, end_hours: 3 },
      unit_id: 'grams',
    },
  };
  await renderApp(
    <QuantityResult
      value={{
        spec,
        unit: '1',
        window: {
          kind: 'all',
          instance_id: null,
          start_hours: null,
          end_hours: null,
          event_hours: null,
          reason: null,
          evidence: {},
        },
        metric: 'Product',
        acquisition: null,
        doubling_time_hours: null,
        interval: null,
        resolver_exclusions: {},
        result: {
          method: 'max:v1',
          value: 2.5,
          reason: null,
          outcome: 'value',
          run_id: runId,
          implementation_digest: 'a'.repeat(64),
          evaluator_version: 4,
          origin_ids: [],
          tie_count: null,
          time_hours: null,
          event_time_hours: null,
          distance_hours: null,
          accounting: {
            included: 2,
            non_finite: 0,
            missing_value: 0,
            quality_excluded: 0,
            untimed: 0,
            outside_window: 0,
          },
        },
      }}
    />
  );
  expect(screen.getByText(/Product · Maximum · All readings/)).toBeVisible();
  expect(screen.getByText(/Reference · Minimum · 1 to 3 h/)).toBeVisible();
  expect(screen.getByText('2.5')).toBeVisible();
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

it('anchors a net formation cutoff at inoculation', async () => {
  const { api, user } = await openQuantities([{ ...series, species: 'product' }]);
  await user.click(await screen.findByRole('button', { name: 'Add quantity' }));
  await user.selectOptions(
    await screen.findByRole('combobox', { name: 'Quantity' }),
    'net_formation:v1'
  );
  await user.type(screen.getByLabelText('Maximum gap (h)'), '4');
  await user.click(screen.getByLabelText('All readings'));
  expect(screen.queryByLabelText('Start (h)')).not.toBeInTheDocument();
  const end = screen.getByLabelText('End (h)');
  await user.clear(end);
  await user.type(end, '4');
  expect(screen.getByRole('img', { name: /window from 0 to 4 hours/ })).toBeVisible();
  await user.click(previewButton());
  await waitFor(() =>
    expect(api.lastRequest('post', '/api/runs/{run_id}/quantities/preview').body).toMatchObject({
      selection: { window: { kind: 'interval', start_hours: 0, end_hours: 4 } },
    })
  );
});

it('keeps the delivery counter when editing and protects unsupported productivity definitions', async () => {
  const product = { ...series, name: 'Ethanol', metric_id: 'ethanol', species: 'ethanol' };
  const delivered = {
    ...product,
    name: 'Ethanol added',
    metric_id: 'fed',
    quantity_kind: 'cumulative_amount_delivered',
  };
  const binding = (metric_id: string) => ({
    metric_id,
    assay_method: null,
    source_kind: 'measurements' as const,
    acquisition_selection: {
      policy: 'explicit_per_run:v1' as const,
      bindings: [{ run_id: runId, acquisition_id: series.acquisition.id }],
    },
  });
  const rows: QuantityRead[] = (
    [
      ['whole_cycle', 'broth'],
      ['culture_average', 'broth'],
      ['final_pre_harvest', 'supernatant'],
    ] as const
  ).map(([variant, product_matrix]) => ({
    id: variant,
    name: variant,
    job_id: variant,
    state: 'succeeded',
    failure: null,
    published: null,
    selection: null,
    spec: {
      schema_version: 2,
      selection: {
        quality: ['good'],
        window: { kind: 'all' },
        missing_policy: 'no_result_with_reason',
      },
      inputs: { concentration: binding('ethanol'), delivered: binding('fed') },
      calculation: {
        method: 'volumetric_productivity:v1',
        product_matrix,
        parameters: {
          variant,
          max_bracket_gap_hours: 5,
          ...(variant === 'whole_cycle' ? { turnaround_hours: 4 } : {}),
        },
      },
    },
  }));
  for (const row of rows) {
    if (row.spec.schema_version !== 2) throw new Error('Expected balance');
    row.published = {
      analysis_result_id: row.id,
      analysis_run_id: row.job_id,
      computed_at: '2026-01-01T00:00:00Z',
      manifest_id: row.id,
      stale_reasons: [],
      value: {
        spec: row.spec,
        inputs: {},
        convention_version: 1,
        doubling_time_hours: null,
        interval: null,
        result: balanceResult({
          method: 'volumetric_productivity:v1',
          run_id: runId,
          unit: 'g/(L·h)',
          basis: null,
        }),
      },
    };
  }
  const { user, api } = await openQuantities([product, delivered], rows);
  expect(await screen.findAllByText(/cannot be edited here/)).toHaveLength(2);
  expect(screen.getByText(/Supernatant · Product formed per final liter/)).toBeVisible();
  expect(screen.getByText(/Broth · Net product formed/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Edit' }));
  expect(await screen.findByLabelText('Delivered')).toHaveDisplayValue(/Ethanol added/);
  await user.click(previewButton());
  await waitFor(() =>
    expect(api.lastRequest('post', '/api/runs/{run_id}/quantities/preview').body).toMatchObject({
      inputs: { delivered: { metric_id: 'fed' } },
      calculation: { parameters: { variant: 'culture_average' } },
    })
  );
});

it('previews cell-days over the same window for density and viability', async () => {
  const { api, user } = await openQuantities([
    {
      ...series,
      metric_id: 'vcd',
      species: 'viable_cells',
      name: 'Viable cell density',
      unit: '10^6 cells/mL',
      unit_id: 'density',
    },
    { ...series, metric_id: 'viability', name: 'Cell viability', unit: '%', unit_id: 'percent' },
  ]);
  await user.click(await screen.findByRole('button', { name: 'Add calculation' }));
  await user.selectOptions(
    await screen.findByLabelText('Series'),
    screen.getByRole('option', { name: /Viable cell density/ })
  );
  await user.selectOptions(await screen.findByLabelText('Calculation step'), 'viable_area:v1');
  await user.selectOptions(screen.getByLabelText('Viability series (%)'), '0');
  await user.type(screen.getByLabelText('Viability at both ends (%)'), '90');
  await user.type(screen.getByLabelText('Maximum gap (h)'), '24');
  await user.click(screen.getByRole('checkbox', { name: 'All readings' }));
  await user.click(previewButton());
  await waitFor(() =>
    expect(api.lastRequest('post', '/api/runs/{run_id}/quantities/preview').body).toMatchObject({
      formula: {
        operation: 'viable_area:v1',
        input_unit_id: 'density',
        threshold: 90,
        gap_hours: 24,
        right: { unit_id: 'percent', window: { kind: 'interval', start_hours: 1, end_hours: 5 } },
      },
      output: { unit_id: 'cell-days' },
    })
  );
});
