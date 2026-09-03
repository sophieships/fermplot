import { z } from 'zod';
import { QualitySchema } from './common.schema';

/**
 * `detail` stays nullable and optional for rows older than `analysis_warning_snapshot`
 * (`backend/app/services/audit_snapshots.py`), which always writes `code` and `message`.
 */
export const AnalysisWarningSchema = z.object({
  code: z.string().min(1),
  message: z.string().min(1),
  detail: z.record(z.string(), z.unknown()).nullable().optional(),
});

export const AnalysisRunListItemSchema = z.object({
  id: z.string().min(1),
  run_id: z.string().min(1).nullable().optional(),
  analysis_type: z.string().min(1),
  method_version: z.string().min(1),
  // The only surviving record of the filter a derived-metric row was computed under once
  // `latest_for_run` (`backend/app/services/derived_metrics.py`) drops it.
  quality_filter: z.array(QualitySchema).nullable().optional(),
  warnings: z.array(AnalysisWarningSchema).nullable().optional(),
  status: z.string().min(1),
  created_at: z.string(),
  // No `min(1)`: no CHECK keeps the column from holding an empty string.
  created_by: z.string().nullable().optional(),
});

export const AnalysisRunListResponseSchema = z.object({
  analysis_runs: z.array(AnalysisRunListItemSchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
  has_more: z.boolean(),
});

export const AnalysisRunReadSchema = AnalysisRunListItemSchema;

export const AnalysisRunCreateSchema = z.object({
  run_id: z.string().uuid(),
  quality: z.string().min(1).optional(),
  parameters: z.record(z.string(), z.unknown()).optional(),
});

export const DerivedMetricRecomputeRequestSchema = z.object({
  quality: z.string().min(1).optional(),
  parameters: z.record(z.string(), z.unknown()).optional(),
});

/**
 * `value_numeric` is null for series-only result types (`peaks`, payload in `value_json`) and
 * for a scalar the calculation could not produce; `metricValue` in `analysis-tab.tsx` tells them apart.
 */
export const DerivedMetricReadSchema = z.object({
  id: z.string().min(1),
  run_id: z.string().min(1),
  result_type: z.string().min(1),
  variable_code: z.string().min(1).nullable().optional(),
  variable_display_name: z.string().min(1).nullable().optional(),
  method_version: z.string().min(1),
  version: z.number().int().positive(),
  stale: z.boolean(),
  // Labelled server-side (`value_unit`); never infer it from the variable, a growth rate off a
  // `g/L` series is `1/h`. Null whenever `value_numeric` is null or the server named no unit.
  unit: z.string().min(1).nullable().optional(),
  value_numeric: z.number().nullable().optional(),
  // `warnings` rides inside this payload (`_result_payload`) and is parsed as strictly as the
  // run-history warnings, so one malformed entry fails the read rather than vanishing.
  value_json: z
    .object({ warnings: z.array(AnalysisWarningSchema).nullable().optional() })
    .catchall(z.unknown())
    .nullable()
    .optional(),
  computed_quality_filter: z.array(QualitySchema).nullable().optional(),
  created_at: z.string(),
});

export const DerivedMetricListResponseSchema = z.object({
  run_id: z.string().min(1),
  requested_quality_filter: z.array(QualitySchema).min(1),
  metrics: z.array(DerivedMetricReadSchema),
  total: z.number().int().nonnegative(),
});

export const DerivedMetricRecomputeResponseSchema = z.object({
  analysis_run: AnalysisRunReadSchema,
  metrics: z.array(DerivedMetricReadSchema),
});

export type AnalysisWarning = z.infer<typeof AnalysisWarningSchema>;
export type AnalysisRunListItem = z.infer<typeof AnalysisRunListItemSchema>;
export type AnalysisRunListResponse = z.infer<typeof AnalysisRunListResponseSchema>;
export type AnalysisRunRead = z.infer<typeof AnalysisRunReadSchema>;
export type AnalysisRunCreate = z.infer<typeof AnalysisRunCreateSchema>;
export type DerivedMetricRecomputeRequest = z.infer<typeof DerivedMetricRecomputeRequestSchema>;
export type DerivedMetricRead = z.infer<typeof DerivedMetricReadSchema>;
export type DerivedMetricListResponse = z.infer<typeof DerivedMetricListResponseSchema>;
export type DerivedMetricRecomputeResponse = z.infer<typeof DerivedMetricRecomputeResponseSchema>;
