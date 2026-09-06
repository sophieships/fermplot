import { z } from 'zod';
import { UuidSchema } from './common.schema';
import { ConditionDecimalSchema } from './experiment-design.schema';

/**
 * Mirrors `backend/app/schemas/scientific_specs.py` field for field. Every object is strict
 * because the server stores the closed effective spec; a value it would reject must never be
 * shown as a definition.
 */
export const MethodNameSchema = z.enum([
  'min:v1',
  'max:v1',
  'sample_mean:v1',
  'last:v1',
  'event_value:v1',
]);
export const SourceKindSchema = z.enum(['measurements', 'assay_results']);
export const EventSelectionSchema = z.enum(['exact', 'prior', 'next', 'nearest']);
export const SelectableQualitySchema = z.enum(['good', 'suspect']);
const FiniteHours = z.number().finite();
const Label = z.string().trim().min(1);

function uniqueRuns<T extends { run_id: string }>(bindings: T[], context: z.RefinementCtx) {
  if (new Set(bindings.map((binding) => binding.run_id)).size !== bindings.length)
    context.addIssue({ code: 'custom', message: 'A run is bound more than once.' });
}

export const RunAcquisitionBindingSchema = z
  .object({ run_id: UuidSchema, acquisition_id: UuidSchema })
  .strict();
export const RunPhaseBindingSchema = z
  .object({ run_id: UuidSchema, phase_id: UuidSchema })
  .strict();
export const RunEventBindingSchema = z
  .object({ run_id: UuidSchema, event_id: UuidSchema })
  .strict();

export const AcquisitionSelectionSchema = z.discriminatedUnion('policy', [
  z.object({ policy: z.literal('unique_eligible_acquisition:v1') }).strict(),
  z
    .object({
      policy: z.literal('explicit_per_run:v1'),
      bindings: z.array(RunAcquisitionBindingSchema).min(1).superRefine(uniqueRuns),
    })
    .strict(),
]);
export const PhaseSelectorSchema = z.discriminatedUnion('policy', [
  z.object({ policy: z.literal('unique_phase_type:v1'), phase_type: Label }).strict(),
  z
    .object({
      policy: z.literal('explicit_per_run:v1'),
      bindings: z.array(RunPhaseBindingSchema).min(1).superRefine(uniqueRuns),
    })
    .strict(),
]);
export const EventSelectorSchema = z.discriminatedUnion('policy', [
  z.object({ policy: z.literal('unique_event_type:v1'), event_type: Label }).strict(),
  z
    .object({
      policy: z.literal('explicit_per_run:v1'),
      bindings: z.array(RunEventBindingSchema).min(1).superRefine(uniqueRuns),
    })
    .strict(),
]);

export const WindowSchema = z.discriminatedUnion('kind', [
  z.object({ kind: z.literal('all') }).strict(),
  z
    .object({ kind: z.literal('interval'), start_hours: FiniteHours, end_hours: FiniteHours })
    .strict(),
  z.object({ kind: z.literal('phase'), phase: PhaseSelectorSchema }).strict(),
  z.object({ kind: z.literal('event'), event: EventSelectorSchema }).strict(),
]);

export const SpecInputSchema = z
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

export const SpecSelectionSchema = z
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

export const EventValueParametersSchema = z
  .object({ selection: EventSelectionSchema, tolerance_hours: FiniteHours })
  .strict()
  .refine(
    (parameters) =>
      parameters.selection === 'exact'
        ? parameters.tolerance_hours === 0
        : parameters.tolerance_hours > 0,
    { message: 'Exact matching has tolerance 0; other selections need a positive tolerance.' }
  );

export const CalculationSchema = z.discriminatedUnion('method', [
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

export const SpecOutputSchema = z
  .object({ unit_id: UuidSchema.nullable(), dimensionless: z.boolean() })
  .strict()
  .refine((output) => (output.unit_id === null) === output.dimensionless, {
    message: 'Choose an output unit or explicitly declare the value dimensionless.',
    path: ['unit_id'],
  });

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
  );

export const ResponseObjectiveSchema = z.enum([
  'descriptive',
  'maximize',
  'minimize',
  'target',
  'within_range',
]);
export const ResponseDecimalSchema = ConditionDecimalSchema;

export const SpecVersionReadSchema = z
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
    retired_at: z.string().nullable(),
    active_spec: SpecVersionReadSchema,
  })
  .strict();

export const ResponsePageSchema = z
  .object({
    responses: z.array(ResponseDefinitionSchema),
    total: z.number().int().nonnegative(),
    limit: z.number().int().positive(),
    offset: z.number().int().nonnegative(),
  })
  .strict();

const RetirementSchema = z.object({ id: UuidSchema, retire: z.literal(true) }).strict();
// Omitted keeps the stored value, explicit null clears a target or range; the required
// fields may be omitted on an edit but never sent as null.
export const ResponseUpsertSchema = z
  .object({
    id: UuidSchema.optional(),
    label: z.string().trim().min(1).max(120).optional(),
    position: z.number().int().min(1).max(2147483647).optional(),
    objective: ResponseObjectiveSchema.optional(),
    target_value: ResponseDecimalSchema.nullable().optional(),
    range_low: ResponseDecimalSchema.nullable().optional(),
    range_high: ResponseDecimalSchema.nullable().optional(),
    is_primary: z.boolean().optional(),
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
export type SpecWindow = z.infer<typeof WindowSchema>;
export type AcquisitionSelection = z.infer<typeof AcquisitionSelectionSchema>;
export type PhaseSelector = z.infer<typeof PhaseSelectorSchema>;
export type EventSelector = z.infer<typeof EventSelectorSchema>;
export type ResponseObjective = z.infer<typeof ResponseObjectiveSchema>;
export type SpecVersionRead = z.infer<typeof SpecVersionReadSchema>;
export type ResponseDefinition = z.infer<typeof ResponseDefinitionSchema>;
export type ResponsePage = z.infer<typeof ResponsePageSchema>;
export type ResponseUpsert = z.infer<typeof ResponseUpsertSchema>;
export type ResponseBatch = z.infer<typeof ResponseBatchSchema>;
