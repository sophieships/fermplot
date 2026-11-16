import { z } from 'zod';
import { CountSchema, UuidSchema } from './common.schema';
import { RevisionSchema } from './experiments.schema';
import { DigestSchema, RetainedUnitSchema } from './prepared-study.schema';

const Finite = z.number().finite();

const EffectsExclusionSchema = z.enum([
  'reference',
  'archived',
  'unplanned',
  'blank',
  'unclassified',
  'validation',
  'levels_missing',
  'centre_point_off_grid',
]);

export const EffectsRefusalReasonSchema = z.enum([
  'no_factors',
  'replicate_group_inconsistent',
  'undeclared_replicates',
  'non_finite_response',
  'non_positive_response',
  'single_level_factor',
  'empty_cell',
  'no_residual_degrees_of_freedom',
  'rank_deficient',
]);

export const WithheldReasonSchema = z.enum(['responses_not_current', 'no_current_values']);

export const EffectsScaleSchema = z.enum(['raw', 'log']);

const EffectsTermSchema = z
  .object({
    factors: z.array(z.string()),
    sum_of_squares: Finite,
    numerator_df: z.number().int(),
    denominator_df: z.number().int(),
    f_statistic: Finite.nullable(),
    p_value: Finite,
    resolved: z.boolean(),
  })
  .strict();

const EffectsCellSchema = z
  .object({
    levels: z.array(z.string()),
    units: z.number().int(),
    estimate: Finite,
    low: Finite,
    high: Finite,
  })
  .strict();

const EffectsMarginSchema = z
  .object({
    factor: z.string().nullable(),
    level: z.string().nullable(),
    estimate: Finite,
    low: Finite,
    high: Finite,
  })
  .strict();

const EffectsEffectSchema = z
  .object({
    factor: z.string().nullable(),
    level: z.string().nullable(),
    reference: z.string().nullable(),
    estimate: Finite,
    low: Finite,
    high: Finite,
    smallest_resolvable: Finite,
    resolved: z.boolean(),
  })
  .strict();

const EffectsUnitSchema = z
  .object({
    unit_id: z.string(),
    unit_name: z.string(),
    run_ids: z.array(UuidSchema),
    response: Finite,
    technical_replicates: z.number().int(),
    standardised_residual: Finite.nullable(),
  })
  .strict();

const EffectsLeftOutSchema = z
  .object({
    unit_id: z.string(),
    unit_name: z.string(),
    run_ids: z.array(UuidSchema),
    reason: z.literal('missing_response'),
  })
  .strict();

const EffectsFitSchema = z
  .object({
    model_version: z.number().int(),
    scale: EffectsScaleSchema,
    factors: z.array(z.string()),
    residual_sd: Finite,
    residual_df: z.number().int(),
    residual_sum_of_squares: Finite,
    terms: z.array(EffectsTermSchema),
    cells: z.array(EffectsCellSchema),
    margins: z.array(EffectsMarginSchema),
    effects: z.array(EffectsEffectSchema),
    units: z.array(EffectsUnitSchema),
    left_out: z.array(EffectsLeftOutSchema),
    largest_residual: EffectsUnitSchema.nullable(),
  })
  .strict();

const EffectsRefusalSchema = z
  .object({
    reason: EffectsRefusalReasonSchema,
    unit_id: z.string().nullable(),
    unit_name: z.string().nullable(),
    replicate_group: z.string().nullable(),
    factors: z.array(z.string()),
    levels: z.array(z.string().nullable()),
  })
  .strict();

const responseBase = {
  response_id: UuidSchema,
  label: z.string(),
  scale: EffectsScaleSchema,
  output_unit: RetainedUnitSchema.nullable(),
  inputs_digest: DigestSchema.nullable(),
  exclusions: z.partialRecord(EffectsExclusionSchema, z.number().int().min(1)),
};

const ResponseEffectsSchema = z.discriminatedUnion('outcome', [
  z
    .object({
      ...responseBase,
      outcome: z.literal('fitted'),
      fit: EffectsFitSchema,
      refusal: z.null(),
      withheld: z.null(),
    })
    .strict(),
  z
    .object({
      ...responseBase,
      outcome: z.literal('refused'),
      fit: z.null(),
      refusal: EffectsRefusalSchema,
      withheld: z.null(),
    })
    .strict(),
  z
    .object({
      ...responseBase,
      outcome: z.literal('withheld'),
      fit: z.null(),
      refusal: z.null(),
      withheld: WithheldReasonSchema,
    })
    .strict(),
]);

export const StudyEffectsReadSchema = z
  .object({
    experiment_id: UuidSchema,
    record_revision: RevisionSchema,
    context_revision: RevisionSchema,
    model_version: z.number().int(),
    active_responses: CountSchema,
    responses: z.array(ResponseEffectsSchema),
  })
  .strict();

export type EffectsExclusion = z.infer<typeof EffectsExclusionSchema>;
export type EffectsRefusalReason = z.infer<typeof EffectsRefusalReasonSchema>;
export type WithheldReason = z.infer<typeof WithheldReasonSchema>;
export type EffectsFit = z.infer<typeof EffectsFitSchema>;
export type EffectsRefusal = z.infer<typeof EffectsRefusalSchema>;
export type ResponseEffects = z.infer<typeof ResponseEffectsSchema>;
export type StudyEffectsRead = z.infer<typeof StudyEffectsReadSchema>;
