import { z } from 'zod';
import { CountSchema, DatetimeSchema, UuidSchema } from './common.schema';
import {
  ConditionDecimalSchema,
  ConditionKindSchema,
  DesignRoleSchema,
  ReplicateKindSchema,
} from './experiment-design.schema';
import {
  MethodNameSchema,
  ResponseDecimalSchema,
  ResponseFailureCodeSchema,
  ResponseJobStateSchema,
  ResponseObjectiveSchema,
  RetainedRateContextSchema,
  ScientificSpecV1Schema,
  SpecOutputSchema,
  TiterBasisSchema,
} from './experiment-responses.schema';
import { RevisionSchema } from './experiments.schema';

export const DigestSchema = z.string().regex(/^[0-9a-f]{64}$/);

import { JsonValueSchema } from './common.schema';

const OutcomeSchema = z.enum(['value', 'missing', 'incompatible', 'ambiguous']);
const ReasonCodeSchema = z.enum([
  'output_unit_incompatible',
  'acquisition_none_eligible',
  'acquisition_ambiguous',
  'acquisition_binding_missing',
  'phase_missing',
  'phase_repeated',
  'phase_open',
  'phase_binding_missing',
  'event_missing',
  'harvest_continuous_run',
  'titer_partner_missing',
  'titer_partner_ambiguous',
  'event_repeated',
  'event_untimed',
  'event_binding_missing',
  'event_span_reversed',
  'event_kind_mismatch',
  'native_time_frame_incompatible',
  'no_eligible_observations',
  'no_candidate_within_tolerance',
  'non_finite_value',
  'insufficient_rate_observations',
  'degenerate_rate_time',
  'untimed_observation',
  'tied_winning_time',
  'tied_winning_candidate',
]);
const ResolverReasonSchema = z.enum([
  'acquisition_unresolved',
  'metric_identity_unresolved',
  'observation_withheld',
  'evidence_unresolved',
  'unit_provenance_missing',
  'metric_lineage_mismatch',
  'unit_lineage_mismatch',
  'mapping_unconfirmed',
  'reported_unit_unresolved',
  'reported_unit_incompatible',
  'reported_unit_missing',
  'canonical_unit_missing',
  'source_unit_assumed',
  'unit_evidence_unreviewed',
  'gas_flow_unchecked',
  'source_unit_not_approved',
  'canonical_unit_mismatch',
  'retained_source_unavailable',
  'projection_alias',
  'acquisition_not_selected',
  'context_unconsumed',
  'log_unit_incompatible',
  'observation_origin_unresolved',
  'result_censored',
]);

const RetainedAccountingSchema = z.object({
  quality_excluded: CountSchema,
  missing_value: CountSchema,
  untimed: CountSchema,
  outside_window: CountSchema,
  non_finite: CountSchema,
  included: CountSchema,
  nonpositive: CountSchema.optional(),
});

const rateFitShape = {
  n: CountSchema,
  r_squared: z.number().finite().min(0).max(1).nullable(),
  r_squared_reason: z.enum(['constant_response', 'fit_unavailable']).nullable(),
  actual_start_hours: z.number().finite().nullable(),
  actual_end_hours: z.number().finite().nullable(),
};

function consistentFit(fit: {
  n: number;
  r_squared: number | null;
  r_squared_reason: string | null;
  actual_start_hours: number | null;
  actual_end_hours: number | null;
}) {
  return (
    (fit.r_squared === null) === (fit.r_squared_reason !== null) &&
    (fit.n === 0
      ? fit.actual_start_hours === null && fit.actual_end_hours === null
      : fit.actual_start_hours !== null &&
        fit.actual_end_hours !== null &&
        fit.actual_start_hours <= fit.actual_end_hours)
  );
}

const FIT_MESSAGE = 'Fit evidence needs consistent R² and included bounds.';

const RetainedRateFitV1Schema = z.object(rateFitShape).refine(consistentFit, FIT_MESSAGE);

const RetainedRateFitSchema = z
  .object({
    ...rateFitShape,
    standard_error: z.number().finite().min(0).nullable(),
    degrees_of_freedom: z.number().int().min(1).nullable(),
    residual_autocorrelation: z.number().min(-1).max(1).nullable(),
    standard_error_reason: z.enum(['autocorrelated_residuals', 'fit_unavailable']).nullable(),
  })
  .refine(consistentFit, FIT_MESSAGE)
  .refine(
    (fit) => (fit.standard_error === null) === (fit.standard_error_reason !== null),
    'A standard error needs a value or its withheld reason.'
  );

const RateIntervalSchema = z.object({
  interval_low: z.number().finite().nullable(),
  interval_high: z.number().finite().nullable(),
});

export const RetainedScalarResultSchema = z
  .object({
    run_id: UuidSchema,
    method: MethodNameSchema,
    outcome: OutcomeSchema,
    accounting: RetainedAccountingSchema,
    value: z.number().finite().nullable(),
    reason: ReasonCodeSchema.nullable(),
    origin_ids: z.array(z.string()).max(8),
    tie_count: CountSchema.nullable(),
    time_hours: z.number().finite().nullable(),
    event_time_hours: z.number().finite().nullable(),
    distance_hours: z.number().finite().nullable(),
    evaluator_version: z.union([z.literal(1), z.literal(2), z.literal(3)]),
    implementation_digest: DigestSchema,
    titer_basis: TiterBasisSchema.optional(),
    titer_partners: z
      .array(
        z.object({
          sample_id: UuidSchema.nullable(),
          sample_code: z.string().nullable(),
          assay_result_id: UuidSchema.nullable(),
          value: z.number().finite().nullable(),
          ambiguous: z.boolean(),
        })
      )
      .max(8)
      .optional(),
    fit: z.union([RetainedRateFitSchema, RetainedRateFitV1Schema]).optional(),
  })
  .refine(
    (scalar) =>
      !scalar.fit || (scalar.method === 'rate:v1' && scalar.fit.n === scalar.accounting.included),
    'Rate fit n must equal included observations.'
  )
  .refine(
    (scalar) => !scalar.fit || 'standard_error' in scalar.fit === scalar.evaluator_version >= 2,
    'Rate fit evidence must match its evaluator version.'
  );

export const RetainedUnitSchema = z.object({
  id: UuidSchema,
  symbol: z.string(),
  base_unit_id: UuidSchema.nullable(),
  factor_numerator: z.number().int().nullable(),
  factor_denominator: z.number().int().nullable(),
  offset_numerator: z.number().int().nullable(),
  offset_denominator: z.number().int().nullable(),
});

const RetainedWindowSchema = z.object({
  kind: z.enum(['all', 'interval', 'phase', 'event', 'event_span', 'unresolved']),
  instance_id: UuidSchema.nullable(),
  start_hours: z.number().finite().nullable(),
  end_hours: z.number().finite().nullable(),
  event_hours: z.number().finite().nullable(),
  reason: ReasonCodeSchema.nullable(),
  evidence: z.record(z.string(), JsonValueSchema),
});

export const PreparedSampleRoleSchema = z.enum(['treatment', 'control', 'blank', 'unclassified']);
const FreshnessSchema = z.enum(['current', 'stale', 'uncomputed', 'unavailable']);
const FreshnessReasonSchema = z.enum([
  'spec_changed',
  'method_changed',
  'resolver_changed',
  'run_changed',
  'catalogue_changed',
  'plan_changed',
]);
const MembershipSchema = z.enum(['home', 'reference']);
const SortDirectionSchema = z.enum(['asc', 'desc']);

const MatrixSortSchema = z.discriminatedUnion('kind', [
  z.object({ kind: z.literal('run_name'), direction: SortDirectionSchema }).strict(),
  z.object({ kind: z.literal('sample_role'), direction: SortDirectionSchema }).strict(),
  z.object({ kind: z.literal('block'), direction: SortDirectionSchema }).strict(),
  z
    .object({
      kind: z.literal('factor'),
      factor_version_id: UuidSchema,
      direction: SortDirectionSchema,
    })
    .strict(),
  z
    .object({
      kind: z.literal('response'),
      response_id: UuidSchema,
      direction: SortDirectionSchema,
    })
    .strict(),
]);
const numericPredicate = {
  operator: z.enum(['lt', 'lte', 'eq', 'gte', 'gt']),
  value: z
    .string()
    .min(1)
    .max(128)
    .regex(/^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/),
};
export const MatrixValueFilterSchema = z.discriminatedUnion('kind', [
  z
    .object({ kind: z.literal('factor'), factor_version_id: UuidSchema, ...numericPredicate })
    .strict(),
  z.object({ kind: z.literal('response'), response_id: UuidSchema, ...numericPredicate }).strict(),
]);
export const matrixControlFields = {
  factor_version_ids: z
    .array(UuidSchema)
    .refine((ids) => new Set(ids).size === ids.length)
    .nullable()
    .optional(),
  condition_kind: ConditionKindSchema.nullable().optional(),
  sort: MatrixSortSchema.nullable().optional(),
  group_by: z.literal('treatment').nullable().optional(),
  value_filter: MatrixValueFilterSchema.nullable().optional(),
};
export const MatrixControlsSchema = z.object(matrixControlFields);
export function refineMatrixControls(
  selection: {
    factor_version_ids?: string[] | null;
    condition_kind?: string | null;
    sort?: MatrixSort | null;
    group_by?: 'treatment' | null;
    value_filter?: MatrixValueFilter | null;
    sort_response_id: string | null;
    direction: SortDirection;
  },
  ctx: z.RefinementCtx
) {
  if (
    (selection.factor_version_ids != null ||
      selection.group_by != null ||
      selection.sort?.kind === 'factor' ||
      selection.value_filter?.kind === 'factor') &&
    selection.condition_kind == null
  ) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ['condition_kind'],
      message: 'Factor controls require an explicit condition source',
    });
  }
  if (selection.sort && (selection.sort_response_id !== null || selection.direction !== 'asc')) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ['sort'],
      message: 'Typed and historical sorting cannot be combined',
    });
  }
}
export type MatrixSort = z.infer<typeof MatrixSortSchema>;
export type MatrixValueFilter = z.infer<typeof MatrixValueFilterSchema>;

export const MATRIX_MAX_COLUMNS = 12;
export const MATRIX_MAX_REFERENCES = 12;
const MATRIX_MAX_RUNS = 512;
export const MATRIX_PAGE_SIZE = 50;
export const MATRIX_MAX_PAGE_SIZE = 200;

const PreparedSelectionSchema = z
  .object({
    ...matrixControlFields,
    run_ids: z.array(UuidSchema).min(1).max(MATRIX_MAX_RUNS).nullable(),
    reference_run_ids: z.array(UuidSchema).max(MATRIX_MAX_REFERENCES),
    response_ids: z.array(UuidSchema).min(1).max(MATRIX_MAX_COLUMNS).nullable(),
    limit: z.number().int().min(1).max(MATRIX_MAX_PAGE_SIZE),
    offset: CountSchema,
    sort_response_id: UuidSchema.nullable(),
    direction: SortDirectionSchema,
  })
  .superRefine(refineMatrixControls);

const PreparedSpecSchema = z.object({
  id: UuidSchema,
  response_id: UuidSchema,
  version: z.number().int().positive(),
  spec_digest: DigestSchema,
  spec: z.union([
    ScientificSpecV1Schema,
    z.looseObject({
      schema_version: z.literal(2),
      inputs: z.record(z.string(), z.looseObject({ metric_id: UuidSchema })),
      calculation: z.looseObject({ method: z.string() }),
    }),
  ]),
});

const PreparedResponseSchema = z.object({
  id: UuidSchema,
  label: z.string(),
  position: z.number().int().positive(),
  objective: ResponseObjectiveSchema,
  target_value: ResponseDecimalSchema.nullable(),
  range_low: ResponseDecimalSchema.nullable(),
  range_high: ResponseDecimalSchema.nullable(),
  is_primary: z.boolean(),
  spec_version_id: UuidSchema,
});

const PreparedConditionSchema = z.object({
  id: UuidSchema,
  factor_id: UuidSchema,
  factor_version_id: UuidSchema,
  binding_id: UuidSchema.nullable().optional(),
  factor_name: z.string(),
  kind: ConditionKindSchema,
  value_numeric: ConditionDecimalSchema.nullable(),
  value_categorical: z.string().nullable(),
  unit_id: UuidSchema.nullable(),
  dimensionless: z.boolean(),
  provenance: z.string().nullable(),
  reason: z.string().nullable(),
});

export const PreparedReplicateKindSchema = ReplicateKindSchema.or(
  z.literal('biological').transform(() => 'independent' as const)
).or(z.literal('technical').transform(() => 'grouped' as const));

const PreparedUnitSchema = z.object({
  id: UuidSchema,
  label: z.string().nullable(),
  position: z.number().int(),
  sample_role: PreparedSampleRoleSchema,
  design_role: DesignRoleSchema,
  block_label: z.string().nullable(),
  replicate_group: z.string().nullable(),
  replicate_kind: PreparedReplicateKindSchema,
  placement: z.string().nullable(),
  conditions: z.array(PreparedConditionSchema),
});

const PreparedJobSchema = z.object({
  id: UuidSchema,
  spec_version_id: UuidSchema,
  state: ResponseJobStateSchema,
  failure_code: ResponseFailureCodeSchema.nullable(),
  control_revision: RevisionSchema,
  created_at: DatetimeSchema,
});

const PreparedAcquisitionSchema = z.object({
  id: UuidSchema,
  source_kind: z.enum(['timeseries', 'assay']),
  instrument_label: z.string().nullable(),
  channel_label: z.string().nullable(),
  technical_replicate_label: z.string().nullable(),
});

export const PreparedEvidenceSchema = z.object({
  rate: RetainedRateContextSchema.optional(),
  output: SpecOutputSchema,
  output_unit: RetainedUnitSchema.nullable(),
  acquisition: PreparedAcquisitionSchema.nullable(),
  metric_id: UuidSchema,
  metric_name: z.string(),
  window: RetainedWindowSchema,
  selected_count: CountSchema.max(25_000_000),
  resolver_exclusions: z.partialRecord(ResolverReasonSchema, CountSchema),
});

const PreparedRefreshStatusSchema = z.enum([
  'current',
  'needed',
  'queued',
  'running',
  'failed',
  'cancelled',
]);
export const OpenPreparedRefreshStatusSchema = PreparedRefreshStatusSchema.extract([
  'queued',
  'running',
]);
export const TerminalPreparedRefreshStatusSchema = PreparedRefreshStatusSchema.extract([
  'current',
  'needed',
  'failed',
  'cancelled',
]);

export const PreparedCellSchema = z.object({
  response_id: UuidSchema,
  spec_version_id: UuidSchema.nullable(),
  analysis_run_id: UuidSchema.nullable(),
  analysis_result_id: UuidSchema.nullable(),
  input_manifest_id: UuidSchema.nullable(),
  method: MethodNameSchema.nullable(),
  implementation_digest: DigestSchema.nullable(),
  // Inserting defaults into a frozen cell changes the payload its retained hash names.
  resolver_implementation_digest: DigestSchema.nullable().optional(),
  refresh: z
    .object({
      dependency_digest: DigestSchema,
      status: PreparedRefreshStatusSchema,
      job_id: UuidSchema.nullable(),
    })
    .nullable()
    .optional(),
  value_change: z
    .object({
      previous_outcome: OutcomeSchema,
      previous_value: z.number().finite().nullable(),
      previous_reason: ReasonCodeSchema.nullable(),
      new_outcome: OutcomeSchema,
      new_value: z.number().finite().nullable(),
      new_reason: ReasonCodeSchema.nullable(),
      causes: z.array(z.enum(['release', 'catalogue', 'plan', 'data'])).min(1),
      created_at: z.string(),
    })
    .nullable()
    .optional(),
  run_data_revision: RevisionSchema.nullable(),
  catalogue_epoch: RevisionSchema.nullable(),
  plan_registration_id: UuidSchema.nullable(),
  plan_digest: DigestSchema.nullable(),
  freshness: FreshnessSchema,
  freshness_reasons: z.array(FreshnessReasonSchema),
  unavailable_reason: z.enum(['retained_payload_unavailable', 'method_not_runnable']).nullable(),
  scalar: RetainedScalarResultSchema.nullable(),
  rate_interval: RateIntervalSchema.optional(),
  evidence: PreparedEvidenceSchema.nullable(),
  latest_job: PreparedJobSchema.nullable(),
});

const PreparedRunSchema = z.object({
  id: UuidSchema,
  name: z.string(),
  data_revision: RevisionSchema,
  archived: z.boolean(),
  membership: MembershipSchema,
  reference_label: z.string().nullable(),
  reference_removed_at: DatetimeSchema.nullable(),
  unit: PreparedUnitSchema.nullable(),
  cells: z.array(PreparedCellSchema),
});

const PreparedGroupCountSchema = z.object({
  membership: MembershipSchema,
  archived: z.boolean(),
  sample_role: PreparedSampleRoleSchema.nullable(),
  block_label: z.string().nullable(),
  count: CountSchema,
});

const PreparedTotalsSchema = z.object({
  home_runs: CountSchema,
  references: CountSchema,
  runs: CountSchema,
  active_responses: CountSchema,
  unexecuted_units: CountSchema,
  groups: z.array(PreparedGroupCountSchema),
});

const PreparedFactorColumnSchema = z.object({
  factor_id: UuidSchema,
  factor_version_id: UuidSchema,
  factor_name: z.string(),
  kind: z.enum(['numeric', 'categorical']),
  unit_id: UuidSchema.nullable(),
  dimensionless: z.boolean(),
});
const PreparedTreatmentGroupSchema = z.object({
  id: DigestSchema,
  run_ids: z.array(UuidSchema),
  total_runs: z.number().int().positive(),
  first_member_index: CountSchema,
  visible_runs: z.number().int().positive(),
  continued_before: z.boolean(),
  continued_after: z.boolean(),
});

const FilterCoverageSchema = z.object({
  evaluated_runs: CountSchema,
  not_evaluable_runs: CountSchema,
  exclusions: z.array(
    z.object({
      run_id: UuidSchema,
      run_name: z.string(),
      reason: z.discriminatedUnion('kind', [
        z.object({ kind: z.literal('factor'), factor_version_id: UuidSchema }),
        z.object({
          kind: z.literal('response'),
          freshness: FreshnessSchema,
          freshness_reasons: z.array(FreshnessReasonSchema),
          unavailable_reason: PreparedCellSchema.shape.unavailable_reason,
          outcome_reason: ReasonCodeSchema.nullable(),
          failure_code: ResponseFailureCodeSchema.nullable(),
        }),
      ]),
    })
  ),
});

export const PreparedStudySchema = z.object({
  schema_version: z.literal(1),
  experiment_id: UuidSchema,
  experiment_name: z.string(),
  record_revision: RevisionSchema,
  context_revision: RevisionSchema,
  catalogue_epoch: RevisionSchema,
  active_plan_id: UuidSchema.nullable(),
  active_plan_digest: DigestSchema.nullable(),
  selection: PreparedSelectionSchema,
  resolved_run_ids: z.array(UuidSchema),
  cohort_complete: z.boolean(),
  over_capacity: z.boolean(),
  totals: PreparedTotalsSchema,
  factor_columns: z.array(PreparedFactorColumnSchema).optional(),
  filtered_runs: CountSchema.nullable().optional(),
  treatment_groups: z.array(PreparedTreatmentGroupSchema).optional(),
  filter_coverage: FilterCoverageSchema.nullable().optional(),
  responses: z.array(PreparedResponseSchema),
  specs: z.array(PreparedSpecSchema),
  rows: z.array(PreparedRunSchema),
});

export type Outcome = z.infer<typeof OutcomeSchema>;
export type ReasonCode = z.infer<typeof ReasonCodeSchema>;
export type Freshness = z.infer<typeof FreshnessSchema>;
export type FreshnessReason = z.infer<typeof FreshnessReasonSchema>;
export type PreparedSampleRole = z.infer<typeof PreparedSampleRoleSchema>;
export type SortDirection = z.infer<typeof SortDirectionSchema>;
export type PreparedResponse = z.infer<typeof PreparedResponseSchema>;
export type PreparedCell = z.infer<typeof PreparedCellSchema>;
export type PreparedRun = z.infer<typeof PreparedRunSchema>;
export type PreparedStudy = z.infer<typeof PreparedStudySchema>;
