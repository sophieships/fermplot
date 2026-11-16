import { z } from 'zod';
import { CountSchema, DataRevisionSchema, UuidSchema } from './common.schema';
import { AcquisitionReadSchema } from './series.schema';

const SuggestionMetricSchema = z
  .object({ id: UuidSchema, code: z.string().min(1), name: z.string().min(1) })
  .strict();

const SuggestionCandidateSchema = z
  .object({
    metric: SuggestionMetricSchema,
    acquisition: AcquisitionReadSchema.nullable(),
    unit: z.string().nullable(),
  })
  .strict();

const SuggestionRateSchema = z
  .object({
    value: z.number().nullable(),
    unit: z.literal('1/h'),
    doubling_time_hours: z.number().nullable(),
    r_squared: z.number().nullable(),
    n: CountSchema,
    standard_error: z.number().nullable(),
    outcome: z.enum(['value', 'missing', 'incompatible', 'ambiguous']),
    reason: z.string().nullable(),
  })
  .strict();

const SuggestionAccountingSchema = z
  .object({
    quality_excluded: CountSchema,
    missing_value: CountSchema,
    untimed: CountSchema,
    outside_window: CountSchema,
    non_finite: CountSchema,
    included: CountSchema,
    nonpositive: CountSchema,
  })
  .strict();

export const GrowthSuggestionSchema = z
  .object({
    run_id: UuidSchema,
    data_revision: DataRevisionSchema,
    quality: z.array(z.enum(['good', 'suspect'])).min(1),
    evaluator_version: z.number().int(),
    outcome: z.enum([
      'suggested',
      'no_window',
      'no_biomass_metric',
      'metric_choice_required',
      'series_choice_required',
    ]),
    metric: SuggestionMetricSchema.nullable(),
    acquisition: AcquisitionReadSchema.nullable(),
    unit: z.string().nullable(),
    candidates: z.array(SuggestionCandidateSchema),
    window: z.object({ start_hours: z.number(), end_hours: z.number() }).strict().nullable(),
    rate: SuggestionRateSchema.nullable(),
    accounting: SuggestionAccountingSchema.nullable(),
    search_nonpositive_excluded: CountSchema.nullable(),
  })
  .strict()
  .superRefine((suggestion, ctx) => {
    if (suggestion.outcome === 'suggested' && (!suggestion.window || !suggestion.rate)) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['outcome'],
        message: 'a suggested outcome carries a window and a rate',
      });
    }
  });

export type GrowthSuggestion = z.infer<typeof GrowthSuggestionSchema>;
export type GrowthSuggestionCandidate = z.infer<typeof SuggestionCandidateSchema>;
