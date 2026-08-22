import { z } from 'zod';
import { QualitySchema } from './common.schema';

/**
 * One structured analysis diagnostic. Every warning the backend writes goes through
 * `analysis_warning_snapshot` (`backend/app/services/audit_snapshots.py:446-457`), which always
 * fills `code`, `message` and a `detail` object — empty when the code carries no parameters —
 * so requiring the first two is safe against every current writer. `detail` stays nullable and
 * optional as the one concession to rows older than that helper. Unknown keys are stripped
 * rather than rejected, so a warning gaining a field cannot fail a whole page; a *renamed*
 * `code` or `message` would, which is deliberate — the tab renders both.
 */
export const AnalysisWarningSchema = z.object({
  code: z.string().min(1),
  message: z.string().min(1),
  detail: z.record(z.string(), z.unknown()).nullable().optional(),
});

/**
 * The subset of `AnalysisRunRead` the UI reads, shared by the list, single-run and mutation
 * responses (see `AnalysisRunReadSchema` below). Note the endpoints still serialize and send
 * the nested `results` tree; Zod only drops it on arrival.
 */
export const AnalysisRunListItemSchema = z.object({
  id: z.string().min(1),
  run_id: z.string().min(1).nullable().optional(),
  analysis_type: z.string().min(1),
  // NOT NULL on analysis_runs and always written from the method enum, so it is neither
  // absent nor empty even though it is only ever displayed.
  method_version: z.string().min(1),
  // The quality values this run was computed over. Needed to explain an empty derived-metric
  // list: `latest_for_run` drops rows whose filter differs from the requested one
  // (`backend/app/services/derived_metrics.py`, `latest_for_run`), so for a dropped row the run history
  // is the only surviving record of the filter it was computed under.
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
  quality: z.string().min(1).optional(),
  parameters: z.record(z.string(), z.unknown()).optional(),
});

/** `POST /runs/{run_id}/derived-metrics/recompute` body. */
export const DerivedMetricRecomputeRequestSchema = z.object({
  quality: z.string().min(1).optional(),
  parameters: z.record(z.string(), z.unknown()).optional(),
});

/**
 * One materialized derived metric. `stale` is computed per-row by the backend, so the raw
 * lineage hashes it also sends are left unmodelled. `computed_quality_filter` always equals the
 * requested one for a row that survives `latest_for_run`; it is kept because it is the row's own
 * record of that fact, while the mismatch the tab explains has to come from the run history.
 * `value_numeric` is null both for series-only result types (`peaks`), whose payload lives in
 * `value_json`, and for a scalar the calculation could not produce; `metricValue` in
 * `analysis-tab.tsx` is what tells the two apart.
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
  // The unit of `value_numeric`, composed server-side from the parent analysis run's
  // selected variables (`backend/app/services/derived_metrics.py`, `value_unit`). The row
  // itself stores no unit, and the tab must never infer one from the variable: a growth rate
  // off a `g/L` biomass series is `1/h`. Null whenever the server could not name one.
  unit: z.string().min(1).nullable().optional(),
  value_numeric: z.number().nullable().optional(),
  // Shaped only where the tab reads it. `warnings` is the row's own diagnostics list, which
  // rides inside this payload rather than in a field of its own
  // (`backend/app/services/derived_metrics.py`, `_result_payload`); it is parsed as strictly
  // as the run-history warnings, so one malformed entry fails the whole metrics read rather
  // than vanishing — deliberately loud, because a dropped diagnostic is worse than a visibly
  // broken table. Every other key (`scalar_outputs`, `series_outputs`, `window_outputs`)
  // passes through unknown.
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

/**
 * A recompute's own outputs. The `requested_quality_filter` and `current_lineage_hash` it also
 * sends are not modelled: the tab re-reads the derived-metric list afterwards, which carries
 * the authoritative filter and the per-row freshness.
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
