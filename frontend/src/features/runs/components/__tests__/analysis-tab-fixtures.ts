import type { AnalysisRunListItem } from '@/lib/api/endpoints/analysis';
import type { components } from '@/lib/api/generated/openapi';
import { SUGGESTION_RUN_ID as runId } from './growth-suggestion-fixtures';

export function analysisRun(overrides: Partial<AnalysisRunListItem> = {}): AnalysisRunListItem {
  return {
    id: 'analysis-1',
    run_id: runId,
    analysis_type: 'growth_rate',
    method_version: 'growth_rate.v2',
    input_query: null,
    parameters: null,
    study_response: null,
    older_execution_count: 0,
    results: [],
    quality_filter: ['good', 'suspect'],
    warnings: null,
    status: 'completed',
    created_at: '2026-08-10T09:00:00Z',
    created_by: 'scientist',
    ...overrides,
  };
}

type BalanceResult = components['schemas']['RetainedBalanceResult'];
type ElementLedger = components['schemas']['RetainedElementClosure'];
type ElementTerms = components['schemas']['ClosureTerms'];

export function studyClosure(
  label: string,
  outputs: Partial<BalanceResult>,
  parameters: AnalysisRunListItem['parameters'] = null
) {
  return analysisRun({
    id: label,
    method_version: outputs.method ?? 'closure:v1',
    analysis_type: 'scientific_scalar',
    parameters,
    study_response: {
      experiment_id: 'ffffffff-1111-4222-8333-444444444444',
      experiment_name: 'Anaerobic batch',
      response_id: label,
      response_label: label,
    },
    results: [
      {
        id: `result-${label}`,
        analysis_run_id: label,
        result_type: 'scientific_scalar',
        created_at: '2026-08-10T09:00:00Z',
        measurement_type_id: null,
        variable_code: null,
        variable_display_name: null,
        scalar_outputs: {
          schema_version: 2,
          method: 'closure:v1',
          outcome: 'value',
          value: 0.9833333333333333,
          reason: null,
          role: null,
          time_hours: null,
          unit: '1',
          basis: 'mol/mol',
          bounds: null,
          coverage: 'complete',
          missing_terms: [],
          operation_mode: 'batch',
          withdrawal_source: 'not_supplied',
          volume_source: 'controller',
          ...outputs,
        } satisfies Partial<BalanceResult>,
        series_outputs: null,
        window_outputs: null,
        warnings: null,
      },
    ],
  });
}

export function terms(overrides: Partial<ElementTerms>): ElementTerms {
  return {
    start_mol: 0,
    end_mol: 0,
    delivered_mol: 0,
    withdrawn_mol: 0,
    removed_mol: 0,
    ...overrides,
  };
}

export const carbonLedger: ElementLedger = {
  element: 'carbon',
  start_hours: 0,
  end_hours: 10,
  volume_source: 'controller',
  withdrawal_source: 'not_supplied',
  coverage: 'complete',
  missing_terms: [],
  terms: {
    glucose: terms({ delivered_mol: 6 }),
    ethanol: terms({ end_mol: 3.6 }),
    biomass: terms({ end_mol: 0.5 }),
    carbon_dioxide: terms({ removed_mol: 1.8 }),
  },
  basis: { glucose: 'liquid', ethanol: 'broth', biomass: 'broth', carbon_dioxide: 'broth' },
  totals: {
    in_mol: 6,
    out_mol: 1.8,
    oxygen_mol: 0,
    accumulated_mol: 4.1,
    unaccounted_mol: 0.1,
    closure: 0.9833333333333333,
    closure_withheld: null,
    closure_if_used: 0.9833333333333333,
    closure_if_used_withheld: null,
    unaccounted_if_used_mol: 0.1,
    left_out_mol: 0,
  },
  unassayed_share: 0,
  left_out: [],
  minor_ingredients: null,
  not_counted: {},
  through_run: [],
};
