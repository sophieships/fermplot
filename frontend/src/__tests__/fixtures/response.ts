import { ids, spec } from '@/features/experiments/__tests__/study-results-fixtures';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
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
  retired_at: null,
  active_spec: {
    id: ids.specVersion,
    version: 1,
    spec,
    spec_digest: 'a'.repeat(64),
    method: 'max:v1',
    metric_id: ids.metric,
    output_unit_id: ids.unit,
    output_dimensionless: false,
    created_at: '2026-09-05T00:00:00Z',
  },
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
      unavailable_reason: 'method_not_runnable',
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

export const responseSaveReceipt: components['schemas']['CommandReceiptRead'] = {
  receipt_id: ids.experiment,
  operation: 'experiment.responses.write',
  idempotency_key: 'ui-test',
  status_code: 200,
  committed_at: '2026-09-05T00:00:00Z',
  result: { kind: 'experiment', id: ids.experiment, record_revision: '2', context_revision: '2' },
};
