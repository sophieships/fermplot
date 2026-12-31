import { ids, spec } from '@/features/experiments/__tests__/study-results-fixtures';
import type { ResponseAuthoring } from '@/lib/api/endpoints/analysis-choices';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import type { MetricListItem } from '@/lib/api/endpoints/metrics';
import type { components } from '@/lib/api/generated/openapi';

const definition: ResponseDefinition = {
  id: ids.response,
  label: 'Peak titer',
  position: 1,
  objective: 'maximize',
  target_value: null,
  range_low: null,
  range_high: null,
  is_primary: true,
  analysis_scale: 'raw',
  quantity: null,
  retired_at: null,
  active_spec: {
    id: ids.specVersion,
    version: 1,
    spec,
    choices: [],
    spec_digest: 'a'.repeat(64),
    method: 'max:v1',
    metric_id: ids.metric,
    output_unit_id: ids.unit,
    output_dimensionless: false,
    created_at: '2026-09-05T00:00:00Z',
  },
};

export const responseAuthoring: ResponseAuthoring = {
  templates: [
    {
      quantity: 'harvest_titer',
      label: 'Product at harvest',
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
  ],
  event_tolerance: {
    rule: 'event_value_tolerance_by_source:v1',
    assay_results: { default_hours: 6, metric_hours: {} },
    measurements: { default_hours: 2, metric_hours: { titer: 0.5 } },
  },
};

/** Choices the server has nothing to say about, beside what it offers a new response. */
export const analysisChoices: components['schemas']['AnalysisChoicesRead'] = {
  choices: {},
  facts: {},
  labels: { kinds: {}, levels: {}, affects: {}, facts: {} },
  response_authoring: responseAuthoring,
};

export function responseDefinition(
  overrides: Partial<ResponseDefinition> = {}
): ResponseDefinition {
  return { ...definition, ...overrides };
}

export function yieldResponseDefinition(
  formedMetric: string,
  consumedMetric: string
): ResponseDefinition {
  return responseDefinition({
    label: 'Yield',
    active_spec: {
      id: ids.specVersion,
      version: 2,
      choices: [],
      spec_digest: 'a'.repeat(64),
      created_at: '2026-09-05T00:00:00Z',
      method: 'yield:v1',
      inputs: [
        { input_key: 'formed_concentration', metric_id: formedMetric },
        { input_key: 'consumed_concentration', metric_id: consumedMetric },
      ],
      output_unit_id: null,
      output_dimensionless: true,
      output_basis: 'g/g',
      output_unit_symbol: '1',
      spec: {
        schema_version: 2,
        inputs: {
          formed_concentration: { ...spec.input, metric_id: formedMetric },
          consumed_concentration: { ...spec.input, metric_id: consumedMetric },
        },
        selection: { ...spec.selection, window: { kind: 'all' } },
        calculation: { method: 'yield:v1', parameters: { max_bracket_gap_hours: 1 } },
      },
    },
  });
}

type SelectedMetric = components['schemas']['SelectedMetric'];

export function selectedMetricFixture(
  overrides: Pick<SelectedMetric, 'id'> & Partial<SelectedMetric>
): SelectedMetric {
  return {
    code: 'titer',
    display_name: 'Titer',
    measurement_category: null,
    default_unit_id: null,
    method: null,
    basis: null,
    wavelength: null,
    assay_type: null,
    is_timeseries: true,
    is_active: true,
    is_reviewed: false,
    updated_at: '2026-09-05T00:00:00Z',
    ...overrides,
  };
}

/** `metric` as the metric catalogue lists it. */
export function listedMetricFixture(metric: SelectedMetric): MetricListItem {
  return { analysis_role: null, quantity_kind: null, reported_as: null, species: null, ...metric };
}

export const responseSaveReceipt: components['schemas']['CommandReceiptRead'] = {
  receipt_id: ids.experiment,
  operation: 'experiment.responses.write',
  idempotency_key: 'ui-test',
  status_code: 200,
  committed_at: '2026-09-05T00:00:00Z',
  result: { kind: 'experiment', id: ids.experiment, record_revision: '2', context_revision: '2' },
};

type BalanceResult = components['schemas']['RetainedBalanceResult'];

export function balanceResult(overrides: Partial<BalanceResult> = {}): BalanceResult {
  return {
    schema_version: 2,
    run_id: ids.run,
    method: 'yield:v1',
    implementation_digest: 'a'.repeat(64),
    outcome: 'value',
    value: 0.5,
    reason: null,
    role: null,
    time_hours: null,
    segment_start_hours: null,
    segment_end_hours: null,
    actual_start_hours: null,
    actual_end_hours: null,
    species: null,
    inoculation_event_count: null,
    sources: [],
    solution: null,
    size_g: null,
    evaluator_version: 3,
    unit: '1',
    basis: 'g/g',
    bounds: null,
    display_value: null,
    volume_source: 'measured',
    withdrawal_source: 'samples',
    deliveries: {},
    ignored_delivered_species: [],
    accounting: {},
    unread_inputs: [],
    repeat_groups: {},
    repeat_disagreements: {},
    calibrations: {},
    opening_amount: null,
    volume_correction: null,
    operation_mode: null,
    sample_share_warnings: [],
    sample_order_assumption: null,
    volume_warning: null,
    fit: null,
    interval_covers: null,
    interval_withheld: 'not_propagated_through_balance',
    coverage: null,
    missing_terms: [],
    closure: null,
    mass_closure: null,
    gas: null,
    ...overrides,
  };
}
