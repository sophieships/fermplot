import { z } from 'zod';
import { QualitySchema } from './common.schema';

/**
 * One structured analysis diagnostic. Every warning the backend writes goes through
 * `analysis_warning_snapshot` (`backend/app/services/audit_snapshots.py:446`), so `code`
 * and `message` are always present; `detail` is free-form per code. Unknown keys are
 * stripped rather than rejected, so a warning gaining a field cannot fail a whole page.
 */
export const AnalysisWarningSchema = z.object({
  code: z.string().min(1),
  message: z.string().min(1),
  detail: z.record(z.string(), z.unknown()).nullable().optional(),
});

/**
 * The subset of `AnalysisRunRead` list consumers use, so `AnalysisRunRead` need not be
 * retyped here. Note the endpoint still serializes and sends the nested `results` tree;
 * Zod only drops it on arrival.
 */
export const AnalysisRunListItemSchema = z.object({
  id: z.string().min(1),
  uploaded_file_id: z.string().min(1).nullable().optional(),
  run_id: z.string().min(1).nullable().optional(),
  analysis_type: z.string().min(1),
  // NOT NULL on analysis_runs and always written from the method enum, so it is neither
  // absent nor empty even though it is only ever displayed.
  method_version: z.string().min(1),
  // The quality values this run was computed over. Needed to explain an empty derived-metric
  // list: `latest_for_run` drops rows whose filter differs from the requested one
  // (`backend/app/services/derived_metrics.py:105-141`), so the run history is the only
  // place the computed filter survives.
  quality_filter: z.array(QualitySchema).nullable().optional(),
  warnings: z.array(AnalysisWarningSchema).nullable().optional(),
  status: z.string().min(1),
  created_at: z.string(),
  // Unconstrained: display-only, and no CHECK keeps the column from holding an empty string.
  created_by: z.string().nullable().optional(),
});

export const AnalysisRunListResponseSchema = z.object({
  analysis_runs: z.array(AnalysisRunListItemSchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
  has_more: z.boolean(),
});

/**
 * `AnalysisRunRead`, as returned by `POST /analysis-runs`, `GET /analysis-runs/{id}` and
 * nested in a recompute response. The same alias as the list item on purpose: callers read
 * the same fields from a single run as from a listed one, and one shape keeps the run
 * history and the mutation responses from drifting apart.
 */
export const AnalysisRunReadSchema = AnalysisRunListItemSchema;

/**
 * `POST /analysis-runs` body. The endpoint also accepts a `file_id` instead of a `run_id`,
 * which #472 deliberately leaves unmodelled: analysis is run-scoped in the UI now.
 */
export const AnalysisRunCreateSchema = z.object({
  run_id: z.string().uuid(),
  // Comma-separated quality values, as the endpoint's `quality` query vocabulary spells them.
  quality: z.string().min(1).optional(),
  parameters: z.record(z.string(), z.unknown()).optional(),
});

/** `POST /runs/{run_id}/derived-metrics/recompute` body. */
export const DerivedMetricRecomputeRequestSchema = z.object({
  quality: z.string().min(1).optional(),
  parameters: z.record(z.string(), z.unknown()).optional(),
});

/**
 * One materialized derived metric. `stale` and `computed_quality_filter` are computed
 * per-row by the backend, so the raw lineage hashes it also sends are left unmodelled.
 * `value_numeric` is null for series-only result types (`peaks`), whose payload lives in
 * `value_json`.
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
  value_numeric: z.number().nullable().optional(),
  value_json: z.record(z.string(), z.unknown()).nullable().optional(),
  computed_quality_filter: z.array(QualitySchema).nullable().optional(),
  created_at: z.string(),
});

export const DerivedMetricListResponseSchema = z.object({
  run_id: z.string().min(1),
  requested_quality_filter: z.array(QualitySchema).min(1),
  metrics: z.array(DerivedMetricReadSchema),
  total: z.number().int().nonnegative(),
});

/**
 * A recompute's own outputs. The requested filter it echoes back is not modelled: the tab
 * re-reads the derived-metric list afterwards, which carries the authoritative filter.
 */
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
