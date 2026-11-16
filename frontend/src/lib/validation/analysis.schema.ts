import { z } from 'zod';
import { CountSchema, QualitySchema } from './common.schema';

/**
 * `detail` stays nullable and optional for rows older than `analysis_warning_snapshot`,
 * which always writes `code` and `message`.
 */
const AnalysisWarningSchema = z.object({
  code: z.string().min(1),
  message: z.string().min(1),
  detail: z.record(z.string(), z.unknown()).nullable().optional(),
});

const AnalysisRunListItemSchema = z.object({
  id: z.string().min(1),
  run_id: z.string().min(1).nullable().optional(),
  analysis_type: z.string().min(1),
  method_version: z.string().min(1),
  // The only surviving record of the filter a derived-metric row was computed under once
  // `latest_for_run` drops it.
  quality_filter: z.array(QualitySchema).nullable().optional(),
  warnings: z.array(AnalysisWarningSchema).nullable().optional(),
  status: z.enum(['completed']),
  created_at: z.string(),
  // No `min(1)`: no CHECK keeps the column from holding an empty string.
  created_by: z.string().nullable().optional(),
});

export const AnalysisRunListResponseSchema = z.object({
  analysis_runs: z.array(AnalysisRunListItemSchema),
  total: CountSchema,
  limit: z.number().int().positive(),
  offset: CountSchema,
  has_more: z.boolean(),
});

export const AnalysisRunReadSchema = AnalysisRunListItemSchema;

export type AnalysisWarning = z.infer<typeof AnalysisWarningSchema>;
export type AnalysisRunListItem = z.infer<typeof AnalysisRunListItemSchema>;
export type AnalysisRunListResponse = z.infer<typeof AnalysisRunListResponseSchema>;
