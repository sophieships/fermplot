import { experimentFixture } from '@/__tests__/fixtures/experiment';
import type {
  JobCommandReceipt,
  ResponseHistoryEntry,
  ResponseJob,
} from '@/lib/api/endpoints/experiment-responses';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import type {
  PreparedCell,
  PreparedRun,
  PreparedStudy,
  PreparedSummary,
} from '@/lib/api/endpoints/study-results';
import type { components } from '@/lib/api/generated/openapi';

const uuid = (seed: string) => `${seed.padEnd(8, '0')}-1111-4222-8333-444444444444`;

export const ids = {
  experiment: uuid('ffffffff'),
  response: uuid('eeeeeeee'),
  secondResponse: uuid('eeeeeee2'),
  specVersion: uuid('dddddddd'),
  run: uuid('cccccccc'),
  secondRun: uuid('ccccccc2'),
  reference: uuid('bbbbbbbb'),
  referenceEntry: uuid('bbbbbbb2'),
  metric: uuid('aaaaaaaa'),
  unit: uuid('99999999'),
  analysisRun: uuid('88888888'),
  analysisResult: uuid('87888888'),
  manifest: uuid('86888888'),
  plan: uuid('77777777'),
  job: uuid('66666666'),
  batch: uuid('65666666'),
  factor: uuid('55555555'),
  factorVersion: uuid('54555555'),
  planUnit: uuid('44444444'),
} as const;

const digest = (character: string) => character.repeat(64);

export const spec = {
  schema_version: 1 as const,
  input: {
    metric_id: ids.metric,
    source_kind: 'measurements' as const,
    acquisition_selection: { policy: 'unique_eligible_acquisition:v1' as const },
    assay_method: null,
  },
  selection: {
    window: { kind: 'all' as const },
    quality: ['good' as const],
    missing_policy: 'no_result_with_reason' as const,
  },
  calculation: { method: 'max:v1' as const, parameters: {} },
  output: { unit_id: ids.unit, dimensionless: false },
};

export const experiment: ExperimentDetail = experimentFixture({
  id: ids.experiment,
  status: 'active',
  record_revision: '7',
  context_revision: '3',
  run_count: 2,
  planned_unit_count: 3,
  bound_unit_count: 2,
});

const outputUnit = {
  id: ids.unit,
  symbol: 'frozen g/L',
  base_unit_id: null,
  factor_numerator: 1,
  factor_denominator: 1,
  offset_numerator: null,
  offset_denominator: null,
};

const evidence = {
  output: { unit_id: ids.unit, dimensionless: false },
  output_unit: outputUnit,
  acquisition: {
    id: uuid('33333333'),
    source_kind: 'timeseries' as const,
    instrument_label: 'Recorded probe',
    channel_label: 'A',
    technical_replicate_label: 'Technical 1',
  },
  metric_id: ids.metric,
  metric_name: 'Frozen titer',
  window: {
    kind: 'all' as const,
    instance_id: null,
    start_hours: null,
    end_hours: null,
    event_hours: null,
    reason: null,
    evidence: {},
  },
  selected_count: 8,
  resolver_exclusions: { observation_withheld: 1 },
};

export const scalarResult = (): components['schemas']['RetainedScalarResult'] => ({
  run_id: ids.run,
  method: 'max:v1',
  outcome: 'value',
  accounting: {
    quality_excluded: 2,
    missing_value: 1,
    untimed: 0,
    outside_window: 0,
    non_finite: 0,
    included: 4,
  },
  value: 13.5,
  reason: null,
  origin_ids: ['origin-4'],
  tie_count: null,
  time_hours: null,
  event_time_hours: null,
  distance_hours: null,
  evaluator_version: 1,
  implementation_digest: digest('c'),
});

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

export function cell(overrides: Partial<PreparedCell> = {}): PreparedCell {
  return {
    response_id: ids.response,
    spec_version_id: ids.specVersion,
    analysis_run_id: ids.analysisRun,
    analysis_result_id: ids.analysisResult,
    input_manifest_id: ids.manifest,
    method: 'max:v1',
    implementation_digest: digest('c'),
    resolver_implementation_digest: null,
    refresh: null,
    run_data_revision: '7',
    catalogue_epoch: '3',
    plan_registration_id: ids.plan,
    plan_digest: digest('b'),
    freshness: 'current',
    freshness_reasons: [],
    unavailable_reason: null,
    scalar: scalarResult(),
    evidence,
    latest_job: null,
    ...overrides,
  };
}

export function run(overrides: Partial<PreparedRun> = {}): PreparedRun {
  return {
    id: ids.run,
    name: 'Run A',
    data_revision: '7',
    archived: false,
    membership: 'home',
    reference_label: null,
    reference_removed_at: null,
    unit: {
      id: ids.planUnit,
      label: 'Unit 1',
      position: 1,
      sample_role: 'treatment',
      design_role: 'factorial',
      block_label: 'Block A',
      replicate_group: 'R1',
      replicate_kind: 'independent',
      placement: 'A1',
      conditions: [],
    },
    cells: [cell()],
    ...overrides,
  };
}

export const preparedResponse = {
  id: ids.response,
  label: 'Peak titer',
  position: 1,
  objective: 'maximize' as const,
  target_value: null,
  range_low: null,
  range_high: null,
  is_primary: true,
  spec_version_id: ids.specVersion,
};

export function withBalance(matrix: PreparedStudy, refresh = false): PreparedStudy {
  const response = {
    ...preparedResponse,
    id: ids.secondResponse,
    label: 'Net formation',
    position: 2,
    is_primary: false,
    spec_version_id: ids.secondResponse,
  };
  return {
    ...matrix,
    responses: [...matrix.responses, response],
    specs: [
      ...matrix.specs,
      {
        id: response.spec_version_id,
        response_id: response.id,
        spec_digest: digest('a'),
        version: 1,
        spec: {
          schema_version: 2,
          inputs: { concentration: spec.input },
          selection: spec.selection,
          calculation: { method: 'net_formation:v1', parameters: { max_bracket_gap_hours: 1 } },
        },
      },
    ],
    rows: matrix.rows.map((row) => ({
      ...row,
      cells: [
        ...row.cells,
        cell({
          response_id: response.id,
          spec_version_id: response.spec_version_id,
          freshness: refresh ? 'uncomputed' : 'unavailable',
          unavailable_reason: refresh ? null : 'method_not_runnable',
          scalar: null,
          evidence: null,
          refresh: refresh
            ? { dependency_digest: digest('b'), status: 'needed', job_id: null }
            : null,
          analysis_run_id: null,
          analysis_result_id: null,
          input_manifest_id: null,
        }),
      ],
    })),
  };
}

export function study(overrides: Partial<PreparedStudy> = {}): PreparedStudy {
  return {
    schema_version: 1,
    experiment_id: ids.experiment,
    experiment_name: 'Study',
    record_revision: '7',
    context_revision: '3',
    catalogue_epoch: '3',
    active_plan_id: ids.plan,
    active_plan_digest: digest('b'),
    selection: {
      run_ids: null,
      reference_run_ids: [],
      response_ids: null,
      limit: 50,
      offset: 0,
      sort_response_id: null,
      direction: 'asc',
    },
    resolved_run_ids: [ids.run],
    cohort_complete: true,
    over_capacity: false,
    totals: {
      home_runs: 2,
      references: 1,
      runs: 3,
      active_responses: 2,
      unexecuted_units: 1,
      groups: [
        {
          membership: 'home',
          archived: false,
          sample_role: 'treatment',
          block_label: 'Block A',
          count: 2,
        },
      ],
    },
    responses: [preparedResponse],
    specs: [
      {
        id: ids.specVersion,
        response_id: ids.response,
        version: 1,
        spec_digest: digest('a'),
        spec,
      },
    ],
    rows: [run()],
    ...overrides,
  };
}

type ScalarHistoryEntry = Omit<ResponseHistoryEntry, 'science'> & {
  science: components['schemas']['ResponseHistoryScience'];
};

export function historyEntry(overrides: Partial<ScalarHistoryEntry> = {}): ScalarHistoryEntry {
  return {
    job_id: ids.job,
    spec_version_id: ids.specVersion,
    analysis_run_id: ids.analysisRun,
    analysis_result_id: ids.analysisResult,
    input_manifest_id: ids.manifest,
    created_at: '2026-09-12T00:00:00Z',
    publication: null,
    science: {
      spec,
      input_evidence: { digest: digest('f'), observation_count: 8, provenance_count: 1 },
      scalar: scalarResult(),
      output_unit: outputUnit,
      units: [outputUnit],
      metric_id: ids.metric,
      metric_name: 'Titer',
      acquisition: null,
      acquisition_reason: null,
      eligible_acquisition_count: 1,
      output_unit_reason: null,
      window: evidence.window,
      selected_count: 8,
      resolver_exclusions: { observation_withheld: 1 },
      run_origin_ts_utc: null,
      run_origin_kind: null,
    },
    dependencies: {
      run_data_revision: '7',
      catalogue_epoch: '3',
      plan_registration_id: ids.plan,
      plan_digest: digest('b'),
      evaluator_implementation_digest: digest('c'),
      resolver_implementation_digest: digest('d'),
    },
    metadata: { runtime_python: '3.12', runtime_implementation: 'CPython', release: null },
    ...overrides,
  };
}

export function job(overrides: Partial<ResponseJob> = {}): ResponseJob {
  return {
    id: ids.job,
    experiment_id: ids.experiment,
    batch_id: ids.batch,
    run_id: ids.run,
    response_id: ids.response,
    spec_version_id: ids.specVersion,
    state: 'running',
    failure_code: null,
    failure_detail: null,
    attempt_count: 1,
    control_revision: '9007199254740993',
    etag: `"response_job:${ids.job}:9007199254740993"`,
    cancel_requested_at: null,
    created_at: '2026-09-05T00:00:00Z',
    finished_at: null,
    result: null,
    ...overrides,
  };
}

export function jobReceipt(): JobCommandReceipt {
  return {
    receipt_id: uuid('11111111'),
    operation: 'response_job.cancel',
    idempotency_key: 'ui-test',
    status_code: 200,
    committed_at: '2026-09-05T00:00:00Z',
    result: {
      kind: 'response_job',
      id: ids.job,
      record_revision: null,
      context_revision: null,
      control_revision: '9007199254740994',
    },
  };
}

export function recomputeReceipt(): JobCommandReceipt {
  return {
    receipt_id: uuid('22222222'),
    operation: 'experiment.responses.recompute',
    idempotency_key: 'ui-test',
    status_code: 202,
    committed_at: '2026-09-05T00:00:00Z',
    result: {
      kind: 'response_job_batch',
      id: ids.batch,
      record_revision: '7',
      context_revision: '3',
      control_revision: null,
    },
  };
}

const statistics = {
  run_count: 2,
  minimum: 11,
  median: 12.25,
  maximum: 13.5,
  mean: 12.25,
};

export function summary(overrides: Partial<PreparedSummary> = {}): PreparedSummary {
  const exclusions = { reference: 1, archived: 1, stale: 1 };
  const roles = [
    {
      sample_role: 'treatment' as const,
      statistics: { ...statistics, run_count: 1, median: 13.5 },
    },
    { sample_role: 'control' as const, statistics: { ...statistics, run_count: 1, median: 11 } },
  ];
  return {
    schema_version: 1,
    experiment_id: ids.experiment,
    experiment_name: 'Study',
    record_revision: '7',
    context_revision: '3',
    catalogue_epoch: '3',
    active_plan_id: ids.plan,
    active_plan_digest: digest('b'),
    selection: {
      run_ids: null,
      reference_run_ids: [],
      response_ids: null,
      limit: 50,
      offset: 0,
      sort_response_id: null,
      direction: 'asc',
    },
    options: { factor_id: null, condition_kind: null },
    totals: {
      home_runs: 2,
      references: 1,
      runs: 3,
      active_responses: 2,
      unexecuted_units: 1,
      groups: [],
    },
    runs: [
      {
        id: ids.run,
        name: 'Run A',
        data_revision: '7',
        membership: 'home',
        archived: false,
        reference_label: null,
        reference_removed: false,
        sample_role: 'treatment',
        block_label: 'Block A',
        replicate_group: 'R1',
        replicate_kind: 'independent',
      },
      {
        id: ids.secondRun,
        name: 'Run B',
        data_revision: '7',
        membership: 'home',
        archived: false,
        reference_label: null,
        reference_removed: false,
        sample_role: 'control',
        block_label: 'Block A',
        replicate_group: 'R1',
        replicate_kind: 'independent',
      },
    ],
    specs: [
      {
        id: ids.specVersion,
        response_id: ids.response,
        version: 1,
        spec_digest: digest('a'),
        spec,
      },
    ],
    responses: [
      {
        response: preparedResponse,
        output_unit: outputUnit,
        candidate_count: 5,
        eligible_count: 2,
        exclusions,
        overall: { candidate_count: 5, exclusions, statistics, roles, range_counts: null },
        blocks: [
          {
            block_label: 'Block A',
            candidate_count: 4,
            exclusions: { archived: 1, stale: 1 },
            statistics,
            roles: roles.map((role) => ({ ...role })),
            range_counts: null,
          },
        ],
        factor: null,
        members: [
          {
            run_id: ids.run,
            value: 13.5,
            analysis_run_id: ids.analysisRun,
            analysis_result_id: ids.analysisResult,
            input_manifest_id: ids.manifest,
            rank: 1,
            score: '13.5',
            tied: true,
          },
          {
            run_id: ids.secondRun,
            value: 13.5,
            analysis_run_id: ids.analysisRun,
            analysis_result_id: ids.analysisResult,
            input_manifest_id: ids.manifest,
            rank: 1,
            score: '13.5',
            tied: true,
          },
        ],
      },
    ],
    ...overrides,
  };
}
