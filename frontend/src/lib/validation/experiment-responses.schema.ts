import { z } from 'zod';
import { CountSchema, DatetimeSchema, JsonValueSchema, UuidSchema } from './common.schema';
import { ConditionDecimalSchema } from './experiment-design.schema';
import { RevisionSchema } from './experiments.schema';

/**
 * Every object is strict
 * because the server stores the closed effective spec; a value it would reject must never be
 * shown as a definition.
 */
export const MethodNameSchema = z.enum([
  'min:v1',
  'max:v1',
  'sample_mean:v1',
  'last:v1',
  'event_value:v1',
  'rate:v1',
]);
export const SourceKindSchema = z.enum(['measurements', 'assay_results']);
export const EventSelectionSchema = z.enum(['exact', 'prior', 'next', 'nearest']);
const SelectableQualitySchema = z.enum(['good', 'suspect']);
const FiniteHours = z.number().finite();
const Label = z.string().trim().min(1);

function uniqueRuns<T extends { run_id: string }>(bindings: T[], context: z.RefinementCtx) {
  if (new Set(bindings.map((binding) => binding.run_id)).size !== bindings.length)
    context.addIssue({ code: 'custom', message: 'A run is bound more than once.' });
}

const RunAcquisitionBindingSchema = z
  .object({ run_id: UuidSchema, acquisition_id: UuidSchema })
  .strict();
const RunPhaseBindingSchema = z.object({ run_id: UuidSchema, phase_id: UuidSchema }).strict();
const RunEventBindingSchema = z.object({ run_id: UuidSchema, event_id: UuidSchema }).strict();

const AcquisitionSelectionSchema = z.discriminatedUnion('policy', [
  z.object({ policy: z.literal('unique_eligible_acquisition:v1') }).strict(),
  z
    .object({
      policy: z.literal('explicit_per_run:v1'),
      bindings: z.array(RunAcquisitionBindingSchema).min(1).superRefine(uniqueRuns),
    })
    .strict(),
]);
const PhaseSelectorSchema = z.discriminatedUnion('policy', [
  z.object({ policy: z.literal('unique_phase_type:v1'), phase_type: Label }).strict(),
  z
    .object({
      policy: z.literal('explicit_per_run:v1'),
      bindings: z.array(RunPhaseBindingSchema).min(1).superRefine(uniqueRuns),
    })
    .strict(),
]);
const EventSelectorSchema = z.discriminatedUnion('policy', [
  z.object({ policy: z.literal('unique_event_type:v1'), event_type: Label }).strict(),
  z
    .object({
      policy: z.literal('explicit_per_run:v1'),
      bindings: z.array(RunEventBindingSchema).min(1).superRefine(uniqueRuns),
    })
    .strict(),
]);

const WindowSchema = z.discriminatedUnion('kind', [
  z.object({ kind: z.literal('all') }).strict(),
  z
    .object({ kind: z.literal('interval'), start_hours: FiniteHours, end_hours: FiniteHours })
    .strict(),
  z.object({ kind: z.literal('phase'), phase: PhaseSelectorSchema }).strict(),
  z.object({ kind: z.literal('event'), event: EventSelectorSchema }).strict(),
]);

const SpecInputSchema = z
  .object({
    metric_id: UuidSchema,
    source_kind: SourceKindSchema,
    acquisition_selection: AcquisitionSelectionSchema,
    assay_method: Label.nullable(),
  })
  .strict()
  .refine((input) => input.assay_method === null || input.source_kind === 'assay_results', {
    message: 'An assay method applies only to assay results.',
    path: ['assay_method'],
  });

const SpecSelectionSchema = z
  .object({
    window: WindowSchema,
    quality: z
      .array(SelectableQualitySchema)
      .min(1)
      .refine((quality) => new Set(quality).size === quality.length, 'Qualities must not repeat.')
      .refine((quality) => quality.includes('good'), 'Good observations are always included.'),
    missing_policy: z.literal('no_result_with_reason'),
  })
  .strict()
  .refine(
    (selection) =>
      selection.window.kind !== 'interval' ||
      selection.window.start_hours <= selection.window.end_hours,
    { message: 'The window start must not exceed its end.', path: ['window', 'end_hours'] }
  );

const EventValueParametersSchema = z
  .object({ selection: EventSelectionSchema, tolerance_hours: FiniteHours })
  .strict()
  .refine(
    (parameters) =>
      parameters.selection === 'exact'
        ? parameters.tolerance_hours === 0
        : parameters.tolerance_hours > 0,
    { message: 'Exact matching has tolerance 0; other selections need a positive tolerance.' }
  );

export const SpecOutputSchema = z
  .object({ unit_id: UuidSchema.nullable(), dimensionless: z.boolean() })
  .strict()
  .refine((output) => (output.unit_id === null) === output.dimensionless, {
    message: 'Choose an output unit or explicitly declare the value dimensionless.',
    path: ['unit_id'],
  });

const RateFitSchema = z.enum(['linear', 'log_linear']);
const RateParametersSchema = z
  .object({
    fit: RateFitSchema,
    input_basis: SpecOutputSchema,
  })
  .strict();
export const RateApprovalSchema = z
  .object({
    fit: RateFitSchema,
    input_basis: SpecOutputSchema,
    output_unit_id: UuidSchema,
    rationale: z.string().trim().min(1),
  })
  .strict();
const RateUnitPinSchema = z
  .object({
    output_unit_id: UuidSchema,
    numerator_unit_id: UuidSchema.nullable(),
  })
  .strict();
export const RetainedRateContextSchema = z
  .object({
    relation: RateUnitPinSchema,
    approval: RateApprovalSchema,
  })
  .strict();
export type RateChoice = z.infer<typeof RetainedRateContextSchema>;

const CalculationSchema = z.discriminatedUnion('method', [
  z.object({ method: z.literal('rate:v1'), parameters: RateParametersSchema }).strict(),
  z
    .object({
      method: z.enum(['min:v1', 'max:v1', 'sample_mean:v1', 'last:v1']),
      parameters: z.object({}).strict(),
    })
    .strict(),
  z
    .object({ method: z.literal('event_value:v1'), parameters: EventValueParametersSchema })
    .strict(),
]);

export const ScientificSpecV1Schema = z
  .object({
    schema_version: z.literal(1),
    input: SpecInputSchema,
    selection: SpecSelectionSchema,
    calculation: CalculationSchema,
    output: SpecOutputSchema,
  })
  .strict()
  .refine(
    (spec) =>
      (spec.calculation.method === 'event_value:v1') === (spec.selection.window.kind === 'event'),
    { message: 'Value at event pairs only with an event window.', path: ['selection', 'window'] }
  )
  .refine((spec) => spec.calculation.method !== 'rate:v1' || !spec.output.dimensionless, {
    message: 'Rates require an actual catalogue output unit.',
    path: ['output'],
  });

export const ResponseObjectiveSchema = z.enum([
  'descriptive',
  'maximize',
  'minimize',
  'target',
  'within_range',
]);
export const ResponseDecimalSchema = ConditionDecimalSchema;
export const AnalysisScaleSchema = z.enum(['raw', 'log']);

const SpecVersionReadSchema = z
  .object({
    id: UuidSchema,
    version: z.number().int().positive(),
    spec: ScientificSpecV1Schema,
    spec_digest: z.string().regex(/^[0-9a-f]{64}$/),
    method: MethodNameSchema,
    metric_id: UuidSchema,
    output_unit_id: UuidSchema.nullable(),
    output_dimensionless: z.boolean(),
    created_at: z.string(),
  })
  .strict();

export const ResponseDefinitionSchema = z
  .object({
    id: UuidSchema,
    label: z.string(),
    position: z.number().int().positive(),
    objective: ResponseObjectiveSchema,
    target_value: ResponseDecimalSchema.nullable(),
    range_low: ResponseDecimalSchema.nullable(),
    range_high: ResponseDecimalSchema.nullable(),
    is_primary: z.boolean(),
    analysis_scale: AnalysisScaleSchema,
    retired_at: z.string().nullable(),
    active_spec: SpecVersionReadSchema,
  })
  .strict();

export const ResponsePageSchema = z
  .object({
    responses: z.array(ResponseDefinitionSchema),
    total: CountSchema,
    limit: z.number().int().positive(),
    offset: CountSchema,
  })
  .strict();

const RetirementSchema = z.object({ id: UuidSchema, retire: z.literal(true) }).strict();
// Omitted keeps the stored value, explicit null clears a target or range; the required
// fields may be omitted on an edit but never sent as null.
const ResponseUpsertSchema = z
  .object({
    id: UuidSchema.optional(),
    label: z.string().trim().min(1).max(120).optional(),
    position: z.number().int().min(1).max(2147483647).optional(),
    objective: ResponseObjectiveSchema.optional(),
    target_value: ResponseDecimalSchema.nullable().optional(),
    range_low: ResponseDecimalSchema.nullable().optional(),
    range_high: ResponseDecimalSchema.nullable().optional(),
    is_primary: z.boolean().optional(),
    analysis_scale: AnalysisScaleSchema.optional(),
    spec: ScientificSpecV1Schema.optional(),
  })
  .strict()
  .superRefine((value, context) => {
    if (!value.id)
      for (const field of ['label', 'position', 'spec'] as const)
        if (value[field] === undefined)
          context.addIssue({
            code: 'custom',
            path: [field],
            message: 'Required for a new response.',
          });
  });
export const ResponseBatchSchema = z
  .object({
    responses: z
      .array(z.union([RetirementSchema, ResponseUpsertSchema]))
      .min(1)
      .max(12),
  })
  .strict();

export type MethodName = z.infer<typeof MethodNameSchema>;
export type SourceKind = z.infer<typeof SourceKindSchema>;
export type EventSelection = z.infer<typeof EventSelectionSchema>;
export type ScientificSpecV1 = z.infer<typeof ScientificSpecV1Schema>;
export type ResponseObjective = z.infer<typeof ResponseObjectiveSchema>;
export type AnalysisScale = z.infer<typeof AnalysisScaleSchema>;
export type ResponseDefinition = z.infer<typeof ResponseDefinitionSchema>;
export type ResponsePage = z.infer<typeof ResponsePageSchema>;
export type ResponseBatch = z.infer<typeof ResponseBatchSchema>;

export const ResponseJobStateSchema = z.enum([
  'queued',
  'running',
  'succeeded',
  'failed',
  'cancelled',
]);
export const ResponseFailureCodeSchema = z.enum([
  'authority_revoked',
  'busy_contention',
  'cancelled',
  'capability_disabled',
  'catalogue_changed',
  'child_identity_mismatch',
  'child_start_failed',
  'deadline_exceeded',
  'dependencies_changed',
  'fence_missing',
  'implementation_changed',
  'internal_error',
  'lease_expired',
  'lease_lost',
  'plan_changed',
  'publication_fence_failed',
  'response_retired',
  'spec_version_stale',
  'sql_deadline_exceeded',
  'storage_refused',
  'supervisor_lost',
  'worker_stopped',
]);
export const OpenResponseJobStateSchema = ResponseJobStateSchema.extract(['queued', 'running']);
export const TerminalResponseJobStateSchema = ResponseJobStateSchema.extract([
  'succeeded',
  'failed',
  'cancelled',
]);
const RECOMPUTE_MAX_RUNS = 512;
const RECOMPUTE_MAX_VERSIONS = 12;
const RECOMPUTE_MAX_PAIRS = 6144;
export const JOB_PAGE_SIZE = 50;

// Cancellation sends it back as If-Match, so a value that is not a job control ETag must never reach that header.
const JobEtagSchema = z.string().regex(/^"response_job:[0-9a-fA-F-]{36}:(0|[1-9][0-9]*)"$/);

export const ResponseJobSchema = z
  .object({
    id: UuidSchema,
    experiment_id: UuidSchema,
    batch_id: UuidSchema,
    run_id: UuidSchema,
    response_id: UuidSchema,
    spec_version_id: UuidSchema,
    state: ResponseJobStateSchema,
    failure_code: ResponseFailureCodeSchema.nullable(),
    failure_detail: z.record(z.string(), JsonValueSchema).nullable(),
    attempt_count: CountSchema,
    control_revision: RevisionSchema,
    etag: JobEtagSchema,
    cancel_requested_at: DatetimeSchema.nullable(),
    created_at: DatetimeSchema,
    finished_at: DatetimeSchema.nullable(),
    result: z
      .object({ analysis_run_id: UuidSchema, analysis_result_id: UuidSchema })
      .strict()
      .nullable(),
  })
  .strict();

export const ResponseJobPageSchema = z
  .object({
    jobs: z.array(ResponseJobSchema),
    total: CountSchema,
    limit: z.number().int().min(1).max(200),
    offset: CountSchema,
  })
  .strict();

/** Distinct from `ExperimentReceiptSchema`: a job command references a batch or job, not a study. */
export const JobCommandReceiptSchema = z
  .object({
    receipt_id: UuidSchema,
    operation: z.enum([
      'experiment.responses.recompute',
      'experiment.responses.refresh',
      'response_job.cancel',
    ]),
    idempotency_key: z.string(),
    status_code: z.number().int(),
    committed_at: DatetimeSchema,
    result: z
      .object({
        kind: z.enum(['response_job_batch', 'response_job']),
        id: UuidSchema,
        record_revision: RevisionSchema.nullable(),
        context_revision: RevisionSchema.nullable(),
        control_revision: RevisionSchema.nullable(),
      })
      .strict(),
  })
  .strict();

export const RecomputeRequestSchema = z
  .object({
    run_ids: z.array(UuidSchema).min(1).max(RECOMPUTE_MAX_RUNS),
    spec_version_ids: z.array(UuidSchema).min(1).max(RECOMPUTE_MAX_VERSIONS),
  })
  .strict()
  .superRefine((value, context) => {
    if (new Set(value.run_ids).size !== value.run_ids.length)
      context.addIssue({ code: 'custom', path: ['run_ids'], message: 'Choose each run once.' });
    if (new Set(value.spec_version_ids).size !== value.spec_version_ids.length)
      context.addIssue({
        code: 'custom',
        path: ['spec_version_ids'],
        message: 'Choose each response version once.',
      });
    if (value.run_ids.length * value.spec_version_ids.length > RECOMPUTE_MAX_PAIRS)
      context.addIssue({
        code: 'custom',
        message: `At most ${RECOMPUTE_MAX_PAIRS} run and response pairs can be requested together.`,
      });
  });

export type ResponseJobState = z.infer<typeof ResponseJobStateSchema>;
export type ResponseFailureCode = z.infer<typeof ResponseFailureCodeSchema>;
export type ResponseJob = z.infer<typeof ResponseJobSchema>;
export type ResponseJobPage = z.infer<typeof ResponseJobPageSchema>;
export type JobCommandReceipt = z.infer<typeof JobCommandReceiptSchema>;
export type RecomputeRequest = z.infer<typeof RecomputeRequestSchema>;
