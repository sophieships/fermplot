import { z } from 'zod';
import { DatetimeSchema, UuidSchema } from './common.schema';
import {
  ConditionDecimalSchema,
  ConditionKindSchema,
  DesignRoleSchema,
  ReplicateKindSchema,
} from './experiment-design.schema';
import {
  MethodNameSchema,
  RetainedRateContextSchema,
  ResponseDecimalSchema,
  ResponseJobStateSchema,
  ResponseObjectiveSchema,
  ScientificSpecV1Schema,
  SpecOutputSchema,
} from './experiment-responses.schema';
import { RevisionSchema } from './experiments.schema';

/**
 * Mirrors `backend/app/schemas/prepared_study.py` and the retained records it reuses from
 * `backend/app/schemas/retained_inputs.py`. Every object is strict: the server freezes these
 * projections, so a payload it would not produce must never render as retained science.
 */
export const DigestSchema = z.string().regex(/^[0-9a-f]{64}$/);

import { JsonValueSchema } from './common.schema';

export { JsonValueSchema, type JsonValue } from './common.schema';

export const OutcomeSchema = z.enum(['value', 'missing', 'incompatible', 'ambiguous']);
export const ReasonCodeSchema = z.enum([
  'output_unit_incompatible',
  'acquisition_none_eligible',
  'acquisition_ambiguous',
  'acquisition_binding_missing',
  'phase_missing',
  'phase_repeated',
  'phase_open',
  'phase_binding_missing',
  'event_missing',
  'event_repeated',
  'event_untimed',
  'event_binding_missing',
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
export const ResolverReasonSchema = z.enum([
  'acquisition_unresolved',
  'metric_identity_unresolved',
  'observation_withheld',
  'evidence_unresolved',
  'unit_provenance_missing',
  'metric_lineage_mismatch',
  'unit_lineage_mismatch',
  'reported_unit_unresolved',
  'reported_unit_incompatible',
  'reported_unit_missing',
  'canonical_unit_missing',
  'source_unit_assumed',
  'unit_evidence_unreviewed',
  'source_unit_not_approved',
  'canonical_unit_mismatch',
  'retained_source_unavailable',
  'projection_alias',
  'acquisition_not_selected',
  'context_unconsumed',
  'log_unit_incompatible',
  'observation_origin_unresolved',
]);

const Count = z.number().int().nonnegative();

export const RetainedAccountingSchema = z
  .object({
    quality_excluded: Count,
    missing_value: Count,
    untimed: Count,
    outside_window: Count,
    non_finite: Count,
    included: Count,
    nonpositive: Count.optional(),
  })
  .strict();

export const RetainedRateFitSchema = z
  .object({
    n: Count,
    r_squared: z.number().finite().min(0).max(1).nullable(),
    r_squared_reason: z.enum(['constant_response', 'fit_unavailable']).nullable(),
    actual_start_hours: z.number().finite().nullable(),
    actual_end_hours: z.number().finite().nullable(),
  })
  .strict()
  .refine(
    (fit) =>
      (fit.r_squared === null) === (fit.r_squared_reason !== null) &&
      (fit.n === 0
        ? fit.actual_start_hours === null && fit.actual_end_hours === null
        : fit.actual_start_hours !== null &&
          fit.actual_end_hours !== null &&
          fit.actual_start_hours <= fit.actual_end_hours),
    'Fit evidence needs consistent R² and included bounds.'
  );

export const RetainedScalarResultSchema = z
  .object({
    run_id: UuidSchema,
    method: MethodNameSchema,
    outcome: OutcomeSchema,
    accounting: RetainedAccountingSchema,
    value: z.number().finite().nullable(),
    reason: ReasonCodeSchema.nullable(),
    origin_ids: z.array(z.string()).max(8),
    tie_count: Count.nullable(),
    time_hours: z.number().finite().nullable(),
    event_time_hours: z.number().finite().nullable(),
    distance_hours: z.number().finite().nullable(),
    evaluator_version: z.literal(1),
    implementation_digest: DigestSchema,
    fit: RetainedRateFitSchema.optional(),
  })
  .strict()
  .refine(
    (scalar) =>
      !scalar.fit || (scalar.method === 'rate:v1' && scalar.fit.n === scalar.accounting.included),
    'Rate fit n must equal included observations.'
  );

export const RetainedUnitSchema = z
  .object({
    id: UuidSchema,
    symbol: z.string(),
    base_unit_id: UuidSchema.nullable(),
    factor_numerator: z.number().int().nullable(),
    factor_denominator: z.number().int().nullable(),
    offset_numerator: z.number().int().nullable(),
    offset_denominator: z.number().int().nullable(),
  })
  .strict();

export const RetainedWindowSchema = z
  .object({
    kind: z.enum(['all', 'interval', 'phase', 'event', 'unresolved']),
    instance_id: UuidSchema.nullable(),
    start_hours: z.number().finite().nullable(),
    end_hours: z.number().finite().nullable(),
    event_hours: z.number().finite().nullable(),
    reason: ReasonCodeSchema.nullable(),
    evidence: z.record(JsonValueSchema),
  })
  .strict();

export const PreparedSampleRoleSchema = z.enum(['treatment', 'control', 'blank', 'unclassified']);
export const FreshnessSchema = z.enum(['current', 'stale', 'uncomputed', 'unavailable']);
export const FreshnessReasonSchema = z.enum([
  'spec_changed',
  'method_changed',
  'resolver_changed',
  'run_changed',
  'catalogue_changed',
  'plan_changed',
]);
export const MembershipSchema = z.enum(['home', 'reference']);
export const SortDirectionSchema = z.enum(['asc', 'desc']);

export const MatrixSortSchema = z.discriminatedUnion('kind', [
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

export const MATRIX_DEFAULT_COLUMNS = 4;
export const MATRIX_MAX_COLUMNS = 12;
export const MATRIX_MAX_REFERENCES = 12;
export const MATRIX_MAX_RUNS = 512;
export const MATRIX_PAGE_SIZE = 50;
export const MATRIX_MAX_PAGE_SIZE = 200;

export const PreparedSelectionSchema = z
  .object({
    ...matrixControlFields,
    run_ids: z.array(UuidSchema).min(1).max(MATRIX_MAX_RUNS).nullable(),
    reference_run_ids: z.array(UuidSchema).max(MATRIX_MAX_REFERENCES),
    response_ids: z.array(UuidSchema).min(1).max(MATRIX_MAX_COLUMNS).nullable(),
    limit: z.number().int().min(1).max(MATRIX_MAX_PAGE_SIZE),
    offset: Count,
    sort_response_id: UuidSchema.nullable(),
    direction: SortDirectionSchema,
  })
  .strict()
  .superRefine(refineMatrixControls);

export const PreparedSpecSchema = z
  .object({
    id: UuidSchema,
    response_id: UuidSchema,
    version: z.number().int().positive(),
    spec_digest: DigestSchema,
    spec: ScientificSpecV1Schema,
  })
  .strict();

export const PreparedResponseSchema = z
  .object({
    id: UuidSchema,
    label: z.string(),
    position: z.number().int().positive(),
    objective: ResponseObjectiveSchema,
    target_value: ResponseDecimalSchema.nullable(),
    range_low: ResponseDecimalSchema.nullable(),
    range_high: ResponseDecimalSchema.nullable(),
    is_primary: z.boolean(),
    spec_version_id: UuidSchema,
  })
  .strict();

export const PreparedConditionSchema = z
  .object({
    id: UuidSchema,
    factor_id: UuidSchema,
    factor_version_id: UuidSchema,
    factor_name: z.string(),
    kind: ConditionKindSchema,
    value_numeric: ConditionDecimalSchema.nullable(),
    value_categorical: z.string().nullable(),
    unit_id: UuidSchema.nullable(),
    dimensionless: z.boolean(),
    provenance: z.string().nullable(),
    reason: z.string().nullable(),
  })
  .strict();

export const PreparedUnitSchema = z
  .object({
    id: UuidSchema,
    label: z.string().nullable(),
    position: z.number().int(),
    sample_role: PreparedSampleRoleSchema,
    design_role: DesignRoleSchema,
    block_label: z.string().nullable(),
    replicate_group: z.string().nullable(),
    replicate_kind: ReplicateKindSchema,
    placement: z.string().nullable(),
    conditions: z.array(PreparedConditionSchema),
  })
  .strict();

export const PreparedJobSchema = z
  .object({
    id: UuidSchema,
    spec_version_id: UuidSchema,
    state: ResponseJobStateSchema,
    failure_code: z.string().nullable(),
    control_revision: RevisionSchema,
    created_at: DatetimeSchema,
  })
  .strict();

export const PreparedAcquisitionSchema = z
  .object({
    id: UuidSchema,
    source_kind: z.enum(['timeseries', 'assay']),
    instrument_label: z.string().nullable(),
    channel_label: z.string().nullable(),
    technical_replicate_label: z.string().nullable(),
  })
  .strict();

export const PreparedEvidenceSchema = z
  .object({
    rate: RetainedRateContextSchema.optional(),
    output: SpecOutputSchema,
    output_unit: RetainedUnitSchema.nullable(),
    acquisition: PreparedAcquisitionSchema.nullable(),
    metric_id: UuidSchema,
    metric_name: z.string(),
    window: RetainedWindowSchema,
    selected_count: Count.max(25_000_000),
    resolver_exclusions: z.record(ResolverReasonSchema, Count),
  })
  .strict();

export const PreparedCellSchema = z
  .object({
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
        status: z.enum(['current', 'needed', 'queued', 'running', 'failed', 'cancelled']),
        job_id: UuidSchema.nullable(),
      })
      .strict()
      .nullable()
      .optional(),
    run_data_revision: RevisionSchema.nullable(),
    catalogue_epoch: RevisionSchema.nullable(),
    plan_registration_id: UuidSchema.nullable(),
    plan_digest: DigestSchema.nullable(),
    freshness: FreshnessSchema,
    freshness_reasons: z.array(FreshnessReasonSchema),
    unavailable_reason: z.literal('retained_payload_unavailable').nullable(),
    scalar: RetainedScalarResultSchema.nullable(),
    evidence: PreparedEvidenceSchema.nullable(),
    latest_job: PreparedJobSchema.nullable(),
  })
  .strict();

export const PreparedRunSchema = z
  .object({
    id: UuidSchema,
    name: z.string(),
    data_revision: RevisionSchema,
    archived: z.boolean(),
    membership: MembershipSchema,
    reference_label: z.string().nullable(),
    reference_removed_at: DatetimeSchema.nullable(),
    unit: PreparedUnitSchema.nullable(),
    cells: z.array(PreparedCellSchema),
  })
  .strict();

export const PreparedGroupCountSchema = z
  .object({
    membership: MembershipSchema,
    archived: z.boolean(),
    sample_role: PreparedSampleRoleSchema.nullable(),
    block_label: z.string().nullable(),
    count: Count,
  })
  .strict();

export const PreparedTotalsSchema = z
  .object({
    home_runs: Count,
    references: Count,
    runs: Count,
    active_responses: Count,
    unexecuted_units: Count,
    groups: z.array(PreparedGroupCountSchema),
  })
  .strict();

export const PreparedFactorColumnSchema = z
  .object({
    factor_id: UuidSchema,
    factor_version_id: UuidSchema,
    factor_name: z.string(),
    kind: z.enum(['numeric', 'categorical']),
    unit_id: UuidSchema.nullable(),
    dimensionless: z.boolean(),
  })
  .strict();
export const PreparedTreatmentGroupSchema = z
  .object({
    id: DigestSchema,
    run_ids: z.array(UuidSchema),
    total_runs: z.number().int().positive(),
    first_member_index: Count,
    visible_runs: z.number().int().positive(),
    continued_before: z.boolean(),
    continued_after: z.boolean(),
  })
  .strict();
export type PreparedFactorColumn = z.infer<typeof PreparedFactorColumnSchema>;

export const PreparedStudySchema = z
  .object({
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
    filtered_runs: Count.nullable().optional(),
    treatment_groups: z.array(PreparedTreatmentGroupSchema).optional(),
    responses: z.array(PreparedResponseSchema),
    specs: z.array(PreparedSpecSchema),
    rows: z.array(PreparedRunSchema),
  })
  .strict();

export type Outcome = z.infer<typeof OutcomeSchema>;
export type ReasonCode = z.infer<typeof ReasonCodeSchema>;
export type ResolverReason = z.infer<typeof ResolverReasonSchema>;
export type Freshness = z.infer<typeof FreshnessSchema>;
export type FreshnessReason = z.infer<typeof FreshnessReasonSchema>;
export type PreparedSampleRole = z.infer<typeof PreparedSampleRoleSchema>;
export type SortDirection = z.infer<typeof SortDirectionSchema>;
export type RetainedScalarResult = z.infer<typeof RetainedScalarResultSchema>;
export type RetainedUnit = z.infer<typeof RetainedUnitSchema>;
export type RetainedWindow = z.infer<typeof RetainedWindowSchema>;
export type PreparedSelection = z.infer<typeof PreparedSelectionSchema>;
export type PreparedResponse = z.infer<typeof PreparedResponseSchema>;
export type PreparedSpec = z.infer<typeof PreparedSpecSchema>;
export type PreparedUnit = z.infer<typeof PreparedUnitSchema>;
export type PreparedCondition = z.infer<typeof PreparedConditionSchema>;
export type PreparedJob = z.infer<typeof PreparedJobSchema>;
export type PreparedEvidence = z.infer<typeof PreparedEvidenceSchema>;
export type PreparedCell = z.infer<typeof PreparedCellSchema>;
export type PreparedRun = z.infer<typeof PreparedRunSchema>;
export type PreparedGroupCount = z.infer<typeof PreparedGroupCountSchema>;
export type PreparedTotals = z.infer<typeof PreparedTotalsSchema>;
export type PreparedStudy = z.infer<typeof PreparedStudySchema>;
