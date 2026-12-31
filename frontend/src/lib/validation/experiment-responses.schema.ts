import { z } from 'zod';
import { ChangeReasonNoteSchema, ChangeReasonSchema, UuidSchema } from './common.schema';
import { ConditionDecimalSchema } from './experiment-design.schema';

/**
 * Every spec object is strict, including where a response embeds it, because the server
 * stores the closed effective spec; a value it would reject must never be shown as a
 * definition.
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
const CatalogCode = z.string().regex(/^[a-z][a-z0-9_]*$/);

function uniqueRuns<T extends { run_id: string }>(bindings: T[], context: z.RefinementCtx) {
  if (new Set(bindings.map((binding) => binding.run_id)).size !== bindings.length)
    context.addIssue({ code: 'custom', message: 'A run is bound more than once.' });
}

const RunAcquisitionBindingSchema = z
  .object({ run_id: UuidSchema, acquisition_id: UuidSchema })
  .strict();
const RunPhaseBindingSchema = z.object({ run_id: UuidSchema, phase_id: UuidSchema }).strict();
const RunEventBindingSchema = z
  .object({ run_id: UuidSchema, event_id: UuidSchema, event_kind: CatalogCode.nullish() })
  .strict();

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
  z.object({ policy: z.literal('unique_event_kind:v1'), event_kind: CatalogCode }).strict(),
  z
    .object({
      policy: z.literal('explicit_per_run:v1'),
      bindings: z.array(RunEventBindingSchema).min(1).superRefine(uniqueRuns),
    })
    .strict(),
]);

export type EventSelector = z.infer<typeof EventSelectorSchema>;

const WindowSchema = z.discriminatedUnion('kind', [
  z.object({ kind: z.literal('all') }).strict(),
  z
    .object({ kind: z.literal('interval'), start_hours: FiniteHours, end_hours: FiniteHours })
    .strict(),
  z.object({ kind: z.literal('phase'), phase: PhaseSelectorSchema }).strict(),
  z.object({ kind: z.literal('event'), event: EventSelectorSchema }).strict(),
  z
    .object({ kind: z.literal('event_span'), start: EventSelectorSchema, end: EventSelectorSchema })
    .strict(),
]);

export const TiterBasisSchema = z.enum([
  'concentration',
  'cell_content',
  'mass_fraction',
  'active_titer',
]);
const EventToleranceRuleSchema = z.literal('event_value_tolerance_by_source:v1');

const SpecInputSchema = z
  .object({
    metric_id: UuidSchema,
    source_kind: SourceKindSchema,
    acquisition_selection: AcquisitionSelectionSchema,
    assay_method: Label.nullable(),
    titer_basis: TiterBasisSchema.nullish(),
    density_kg_per_l: z.number().finite().positive().nullish(),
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
  .object({
    selection: EventSelectionSchema,
    tolerance_hours: FiniteHours,
    tolerance_rule: EventToleranceRuleSchema.nullish(),
  })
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

export const RateFitSchema = z.enum(['linear', 'log_linear']);
const RateParametersSchema = z
  .object({
    fit: RateFitSchema,
    input_basis: SpecOutputSchema,
  })
  .strict();
const RateApprovalSchema = z.object({
  fit: RateFitSchema,
  input_basis: SpecOutputSchema,
  output_unit_id: UuidSchema,
  rationale: z.string().trim().min(1),
});
const RateUnitPinSchema = z.object({
  output_unit_id: UuidSchema,
  numerator_unit_id: UuidSchema.nullable(),
});
export const RetainedRateContextSchema = z.object({
  relation: RateUnitPinSchema,
  approval: RateApprovalSchema,
});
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

const FormulaSchema = z
  .object({
    operation: z.enum([
      'ratio:v1',
      'sum:v1',
      'difference:v1',
      'scale:v1',
      'series_ratio:v1',
      'series_difference:v1',
      'linear:v1',
      'change_difference:v1',
      'first_reach:v1',
      'episodes:v1',
      'duration:v1',
      'after_peak:v1',
      'area:v1',
      'viable_area:v1',
      'change:v1',
      'log_change:v1',
      'two_point_rate:v1',
      'two_point_log_rate:v1',
    ]),
    left_name: Label.max(100),
    input_unit_id: UuidSchema,
    threshold: z.number().finite().nullish(),
    comparison: z.enum(['above', 'below', 'at_least', 'at_most']).nullish(),
    gap_hours: z.number().finite().positive().nullish(),
    intercept: z.number().finite().nullish(),
    factor: z.number().finite().nullish(),
    factor_unit: z.enum(['1', 'g/L per OD']).nullish(),
    right: z
      .object({
        name: Label.max(100),
        input: z
          .object({
            metric_id: UuidSchema,
            source_kind: SourceKindSchema,
            acquisition_selection: AcquisitionSelectionSchema,
            assay_method: Label.nullable(),
          })
          .strict(),
        method: z.enum(['last:v1', 'sample_mean:v1', 'min:v1', 'max:v1']),
        unit_id: UuidSchema,
        window: z.union([WindowSchema.options[0], WindowSchema.options[1]]),
        quality: z.array(SelectableQualitySchema).min(1),
      })
      .strict()
      .nullish(),
  })
  .strict();

export const ScientificSpecV1Schema = z
  .object({
    schema_version: z.literal(1),
    input: SpecInputSchema,
    selection: SpecSelectionSchema,
    calculation: CalculationSchema,
    output: SpecOutputSchema,
    formula: FormulaSchema.nullish(),
  })
  .strict()
  .refine(
    (spec) =>
      (spec.calculation.method === 'event_value:v1') === (spec.selection.window.kind === 'event'),
    { message: 'Value at event pairs only with an event window.', path: ['selection', 'window'] }
  )
  .refine((spec) => spec.calculation.method !== 'rate:v1' || !spec.output.dimensionless, {
    message: 'Rates require an actual catalog output unit.',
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

const RetirementSchema = z.object({ id: UuidSchema, retire: z.literal(true) }).strict();
export function responseBatchSchema<TBalanceSpec extends { schema_version: 2 }>() {
  const BalanceSpecSchema = z.custom<TBalanceSpec>(
    (value) =>
      typeof value === 'object' &&
      value !== null &&
      'schema_version' in value &&
      value.schema_version === 2
  );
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
      quantity: z.literal('harvest_titer').optional(),
      spec: z.union([ScientificSpecV1Schema, BalanceSpecSchema]).optional(),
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
  return z
    .object({
      responses: z
        .array(z.union([RetirementSchema, ResponseUpsertSchema]))
        .min(1)
        .max(12),
      change_reason: ChangeReasonSchema.optional(),
      change_reason_note: ChangeReasonNoteSchema.optional(),
    })
    .strict()
    .superRefine((value, context) => {
      const mutatesExisting = value.responses.some((item) => 'id' in item && item.id !== undefined);
      if (mutatesExisting && !value.change_reason) {
        context.addIssue({
          code: 'custom',
          path: ['change_reason'],
          message: 'Select a change reason.',
        });
      }
      if (!value.change_reason && value.change_reason_note) {
        context.addIssue({
          code: 'custom',
          path: ['change_reason_note'],
          message: 'Select a change reason before adding a note.',
        });
      }
      if (value.change_reason === 'other' && !value.change_reason_note) {
        context.addIssue({
          code: 'custom',
          path: ['change_reason_note'],
          message: 'Enter a note when selecting Other.',
        });
      }
    });
}

export type MethodName = z.infer<typeof MethodNameSchema>;
export type SourceKind = z.infer<typeof SourceKindSchema>;
export type EventSelection = z.infer<typeof EventSelectionSchema>;
export type ScientificSpecV1 = z.infer<typeof ScientificSpecV1Schema>;
export type ResponseObjective = z.infer<typeof ResponseObjectiveSchema>;
export type AnalysisScale = z.infer<typeof AnalysisScaleSchema>;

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

export type ResponseFailureCode = z.infer<typeof ResponseFailureCodeSchema>;
export type RecomputeRequest = z.infer<typeof RecomputeRequestSchema>;
