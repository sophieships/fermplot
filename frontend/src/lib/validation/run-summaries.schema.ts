import { z } from 'zod';

/**
 * `last` is the value at the largest curated time, not the largest value. It is null when more
 * than one usable reading shares that time; `tie_count` says how many.
 */
export const RunSummaryAggregationSchema = z.enum(['last', 'mean', 'min', 'max']);

const RunSummaryQualitySchema = z.object({
  good: z.number().int().nonnegative(),
  suspect: z.number().int().nonnegative(),
  bad: z.number().int().nonnegative(),
});

const RunSummarySparklineSchema = z
  .object({
    times: z.array(z.number()),
    values: z.array(z.number()),
    original_point_count: z.number().int().nonnegative(),
  })
  .superRefine((sparkline, ctx) => {
    if (sparkline.times.length !== sparkline.values.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['values'],
        message: `Length (${sparkline.values.length}) must match times length (${sparkline.times.length})`,
      });
    }
  });

const RunSummaryUnavailableReasonSchema = z.enum([
  'multiple_series',
  'no_eligible_series',
  'no_numeric_measurements',
]);

const RunSummaryMetricValueSchema = z.object({
  series_count: z.number().int().nonnegative(),
  unavailable_reason: RunSummaryUnavailableReasonSchema.nullable(),
  excluded_observation_count: z.number().int().nonnegative(),
  code: z.string().min(1),
  aggregation: RunSummaryAggregationSchema,
  value: z.number().finite().nullable().optional(),
  unit: z.string().min(1).nullable().optional(),
  tie_count: z.number().int().nonnegative().nullable().optional(),
});

const RunSummaryEntrySchema = z.object({
  sparkline_series_count: z.number().int().nonnegative(),
  sparkline_unavailable_reason: RunSummaryUnavailableReasonSchema.nullable(),
  run_id: z.string().min(1),
  quality: RunSummaryQualitySchema,
  mappings_to_review: z.number().int().nonnegative(),
  sparkline: RunSummarySparklineSchema.nullable().optional(),
  metrics: z.array(RunSummaryMetricValueSchema).default([]),
});

const RunSummaryColumnSchema = z.object({
  code: z.string().min(1),
  name: z.string().min(1),
  aggregation: RunSummaryAggregationSchema,
  // Null when the runs on the page disagree on the unit.
  unit: z.string().min(1).nullable().optional(),
});

const RunSummaryMetricSchema = z.object({
  code: z.string().min(1),
  name: z.string().min(1),
  unit: z.string().min(1).nullable().optional(),
});

export const RunSummaryResponseSchema = z.object({
  sparkline_metric: RunSummaryMetricSchema.nullable().optional(),
  columns: z.array(RunSummaryColumnSchema).default([]),
  // Runs the caller cannot see are omitted, so this can be shorter than the ids sent.
  runs: z.array(RunSummaryEntrySchema).default([]),
});

export type RunSummaryUnavailableReason = z.infer<typeof RunSummaryUnavailableReasonSchema>;
export type RunSummaryAggregation = z.infer<typeof RunSummaryAggregationSchema>;
export type RunSummarySparkline = z.infer<typeof RunSummarySparklineSchema>;
export type RunSummaryEntry = z.infer<typeof RunSummaryEntrySchema>;
export type RunSummaryResponse = z.infer<typeof RunSummaryResponseSchema>;
