import { z } from 'zod';
import { RunStatus } from '../../features/runs/types';
import { DataRevisionSchema, RunDataRevisionSchema } from './common.schema';

export const MAX_COMPARISON_RUNS = 12;

const NullableDiscoveryStringSchema = z
  .string()
  .min(1)
  .nullable()
  .optional()
  .transform((value) => value ?? null);
const NullableDiscoveryNumberSchema = z
  .number()
  .finite()
  .nullable()
  .optional()
  .transform((value) => value ?? null);

/**
 * The columns `GET /runs` will order by, mirroring the server's allowlist
 * (`backend/app/schemas/runs.py`, `RunSortField`). Anything else is a 422 there, so the
 * URL is parsed through this before it can reach a request.
 */
export const RunSortFieldSchema = z.enum([
  'name',
  'status',
  'start_time',
  'end_time',
  'duration_hours',
  'created_at',
  'program',
  'site',
  'scale_l',
]);
export type RunSortField = z.infer<typeof RunSortFieldSchema>;

export const RunSortOrderSchema = z.enum(['asc', 'desc']);
export type RunSortOrder = z.infer<typeof RunSortOrderSchema>;

export const RunSummarySchema = z.object({
  id: z.string().min(1),
  name: z.string().min(1),
  status: z.nativeEnum(RunStatus),
  data_revision: DataRevisionSchema,
  timezone: z.string().min(1).nullable().optional(),
  run_start_ts_utc: z.string().nullable().optional(),
  run_end_ts_utc: z.string().nullable().optional(),
  created_at: z.string(),
  experiment_id: z.string().min(1).nullable().optional(),
  program: NullableDiscoveryStringSchema,
  site: NullableDiscoveryStringSchema,
  scale_l: NullableDiscoveryNumberSchema,
  organism: NullableDiscoveryStringSchema,
  product: NullableDiscoveryStringSchema,
  model_key: NullableDiscoveryStringSchema,
  operation_mode: NullableDiscoveryStringSchema,
  anomaly_profile: NullableDiscoveryStringSchema,
  campaign: NullableDiscoveryStringSchema,
  seed: z
    .number()
    .int()
    .nullable()
    .optional()
    .transform((value) => value ?? null),
  tags: z
    .array(z.string().min(1))
    .nullable()
    .optional()
    .transform((value) => value ?? null),
  // Elapsed hours, from the run's absolute timestamps when it has them and otherwise from
  // the extent of its curated relative time axis. Null when neither is known.
  //
  // Left optional rather than normalised to null like `seed` and `tags` above: those are
  // read as filter values, where undefined and null behave differently, while this is
  // display-only. Optional also keeps the type tolerant of a server that predates the
  // field, which every fixture and every deployed backend older than this release is.
  duration_hours: z.number().nonnegative().finite().nullable().optional(),
});

/**
 * One run's detail response.
 *
 * The metadata bag arrives as `metadata`, not `run_metadata`: the server field is
 * `RunDetail.run_metadata` with `alias="metadata"` (`backend/app/schemas/runs.py:85`) and
 * FastAPI serializes response models by alias, so `run_metadata` is a name that only ever
 * exists on the server side of the wire. Reading it here left every consumer with
 * `undefined` -- the Overview tab's corpus Details block and its raw Metadata card both
 * rendered nothing at all (#539).
 *
 * The wire key is read and re-exposed under the internal name the UI already uses rather
 * than renamed through every consumer, so `metadata` stays the one place the alias is
 * known. `RunSummary` needs none of this: the list response carries the corpus fields as
 * real, unaliased columns.
 */
export const RunDetailSchema = z
  .object({
    id: z.string().min(1),
    name: z.string().min(1),
    description: z.string().min(1).nullable().optional(),
    status: z.nativeEnum(RunStatus),
    data_revision: DataRevisionSchema,
    timezone: z.string().min(1).nullable().optional(),
    run_start_ts_utc: z.string().nullable().optional(),
    run_end_ts_utc: z.string().nullable().optional(),
    metadata: z.record(z.string(), z.unknown()).nullable().optional(),
    experiment_id: z.string().min(1).nullable().optional(),
    created_at: z.string(),
    updated_at: z.string(),
  })
  .transform(({ metadata, ...run }) => ({ ...run, run_metadata: metadata ?? null }));

/**
 * The statuses a run PATCH may set.
 *
 * Mirrors `RunPatchStatus` (`backend/app/schemas/runs.py:38`), which deliberately omits
 * `archived`: archiving is the admin-gated DELETE, and restoring an archived run is an
 * ordinary PATCH back to one of these. Written as its own enum rather than reusing
 * `RunStatus`, because the two vocabularies are not the same set — `RunStatus` is every
 * status a run may *carry*, this is only the subset a PATCH may *set*.
 */
export const RunPatchStatusSchema = z.enum(['draft', 'running', 'completed']);

/**
 * The run PATCH body, mirroring `RunUpdate` (`backend/app/schemas/runs.py:86-119`).
 *
 * `.strict()` mirrors the server's `extra: "forbid"`, and the refinement mirrors its
 * `_require_one_field` validator. `description` accepts `null` because that is how the
 * server is told to clear it — an empty string would come back as `""` and fail
 * `RunDetailSchema`'s `min(1)`.
 */
export const RunUpdateSchema = z
  .object({
    // Trim first, then measure: `runsAPI.update` sends the PARSED body, so the string the
    // server applies `Field(max_length=255)` to is the trimmed one, not what was typed.
    // Measuring before the trim would reject a 255-character name padded with spaces that
    // the server would have accepted.
    name: z.string().trim().max(255).min(1).optional(),
    description: z.string().min(1).nullable().optional(),
    status: RunPatchStatusSchema.optional(),
  })
  .strict()
  // `Object.values`, not `Object.keys`: zod keeps an explicitly-present-but-undefined key
  // in its output, while `JSON.stringify` drops it. Counting keys would pass
  // `{ name: undefined }` — a natural shape for an edit form — and then PATCH the literal
  // `{}` the server rejects.
  .refine((body) => Object.values(body).some((value) => value !== undefined), {
    message: 'at least one run field must be provided',
  });

export const RunListResponseSchema = z.object({
  runs: z.array(RunSummarySchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
});

/**
 * How a metric column reduces a run's series to one figure.
 *
 * `last` is the value at the largest curated time -- the run's endpoint, which is what a
 * titer column is asked for -- not the largest value.
 */
export const RunSummaryAggregationSchema = z.enum(['last', 'mean', 'min', 'max']);

/** The cap the summary route enforces; the list asks for one page at a time. */
export const MAX_SUMMARY_RUNS = 50;

/** How many metric columns one request may carry. Each is a grouped scan server-side. */
export const MAX_SUMMARY_COLUMNS = 6;

export const RunSummaryQualitySchema = z.object({
  good: z.number().int().nonnegative(),
  suspect: z.number().int().nonnegative(),
  bad: z.number().int().nonnegative(),
});

export const RunSummarySparklineSchema = z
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

export const RunSummaryMetricValueSchema = z.object({
  code: z.string().min(1),
  aggregation: RunSummaryAggregationSchema,
  value: z.number().finite().nullable().optional(),
  unit: z.string().min(1).nullable().optional(),
});

export const RunSummaryEntrySchema = z.object({
  run_id: z.string().min(1),
  quality: RunSummaryQualitySchema,
  mappings_to_review: z.number().int().nonnegative(),
  sparkline: RunSummarySparklineSchema.nullable().optional(),
  metrics: z.array(RunSummaryMetricValueSchema).default([]),
});

export const RunSummaryColumnSchema = z.object({
  code: z.string().min(1),
  name: z.string().min(1),
  aggregation: RunSummaryAggregationSchema,
  // Null when the runs on the page disagree, which the header must not paper over.
  unit: z.string().min(1).nullable().optional(),
});

export const RunSummaryMetricSchema = z.object({
  code: z.string().min(1),
  name: z.string().min(1),
  unit: z.string().min(1).nullable().optional(),
});

export const RunSummaryResponseSchema = z.object({
  sparkline_metric: RunSummaryMetricSchema.nullable().optional(),
  columns: z.array(RunSummaryColumnSchema).default([]),
  // Runs the caller cannot see are absent rather than errors, so this can be shorter
  // than the id list that was sent.
  runs: z.array(RunSummaryEntrySchema).default([]),
});

export const RunFacetValueSchema = z.union([z.string(), z.number().finite()]);

export const RunFacetBucketSchema = z.object({
  value: RunFacetValueSchema,
  count: z.number().int().nonnegative(),
});

export const RunFacetFieldSchema = z.object({
  buckets: z.array(RunFacetBucketSchema).max(50),
  missing_count: z.number().int().nonnegative(),
});

export const RunFacetsSchema = z.object({
  program: RunFacetFieldSchema,
  site: RunFacetFieldSchema,
  scale_l: RunFacetFieldSchema,
  organism: RunFacetFieldSchema,
  product: RunFacetFieldSchema,
  model_key: RunFacetFieldSchema,
  operation_mode: RunFacetFieldSchema,
  anomaly_profile: RunFacetFieldSchema,
  campaign: RunFacetFieldSchema,
  seed: RunFacetFieldSchema,
  tags: RunFacetFieldSchema,
});

export const RunFacetsResponseSchema = z.object({
  facets: RunFacetsSchema,
  total: z.number().int().nonnegative(),
});

export const RunComparisonAlignmentModeSchema = z.enum(['relative', 'absolute']);
export const RunComparisonCompatibilityModeSchema = z.enum(['warn', 'strict']);
export const RunComparisonQualitySchema = z.enum(['good', 'suspect', 'bad']);
export const RunComparisonWarningCodeSchema = z.enum([
  'unit_mismatch',
  'basis_mismatch',
  'method_mismatch',
  'missing_anchor',
  'missing_phase',
  'unsafe_conversion',
  'legacy_metric_identity',
  'series_downsampled',
  'missing_absolute_timestamps',
  'metadata_incomplete',
  'missing_relative_time',
  'non_numeric_skipped',
  'no_curated_measurements',
]);

export const RunComparisonRequestSchema = z.object({
  run_ids: z.array(z.string().uuid()).min(1).max(MAX_COMPARISON_RUNS),
  metrics: z.array(z.string().trim().min(1)).min(1).nullable().optional(),
  alignment: RunComparisonAlignmentModeSchema.optional(),
  max_points_per_series: z.number().int().min(10).max(10000).optional(),
  quality: z.array(RunComparisonQualitySchema).min(1).nullable().optional(),
  event_anchor: z.string().trim().min(1).nullable().optional(),
  phase_filter: z.string().trim().min(1).nullable().optional(),
  requested_unit: z.string().trim().min(1).nullable().optional(),
  compatibility_mode: RunComparisonCompatibilityModeSchema.optional().default('warn'),
});

export const RunComparisonAlignmentSchema = z
  .object({
    mode: RunComparisonAlignmentModeSchema,
    x_field: z.enum(['time_hours', 'ts_utc']),
    sparse: z.literal(true),
    interpolation: z.literal('none'),
  })
  .superRefine((alignment, ctx) => {
    const expectedXField = alignment.mode === 'absolute' ? 'ts_utc' : 'time_hours';
    if (alignment.x_field !== expectedXField) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['x_field'],
        message: `x_field must be ${expectedXField} when mode is ${alignment.mode}`,
      });
    }
  });

export const RunComparisonPointSchema = z.object({
  time_hours: z.number(),
  ts_utc: z.string().datetime().nullable().optional(),
  value: z.number(),
  quality: RunComparisonQualitySchema,
});

export const RunComparisonSeriesSchema = z
  .object({
    run_id: z.string().uuid(),
    variable_name: z.string().min(1),
    variable_display_name: z.string().min(1),
    unit: z.string().min(1).nullable().optional(),
    points: z.array(RunComparisonPointSchema),
    point_count: z.number().int().nonnegative(),
    // Optional: a server predating the per-variable downsampling work sends no
    // original count, and its responses must keep parsing.
    original_point_count: z.number().int().nonnegative().optional(),
    downsampled: z.boolean(),
  })
  .superRefine((series, ctx) => {
    if (series.point_count !== series.points.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['point_count'],
        message: `point_count (${series.point_count}) must match points length (${series.points.length})`,
      });
    }

    series.points.forEach((point, idx) => {
      const previousPoint = series.points[idx - 1];
      if (previousPoint !== undefined && point.time_hours < previousPoint.time_hours) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['points', idx, 'time_hours'],
          message: 'Points must be sorted by time_hours',
        });
      }
    });
  });

export const RunComparisonMetricSchema = z.object({
  variable_name: z.string().min(1),
  variable_display_name: z.string().min(1),
  units: z.array(z.string().min(1)),
  run_ids: z.array(z.string().uuid()),
});

export const RunComparisonMissingSeriesSchema = z.object({
  run_id: z.string().uuid(),
  variable_name: z.string().min(1),
  reason: z.literal('no_numeric_measurements'),
});

export const RunComparisonWarningSchema = z.object({
  code: RunComparisonWarningCodeSchema,
  message: z.string().min(1),
  detail: z.record(z.string(), z.unknown()).default({}),
});

export const RunComparisonResponseSchema = z
  .object({
    request: RunComparisonRequestSchema.extend({
      alignment: RunComparisonAlignmentModeSchema,
      max_points_per_series: z.number().int().min(10).max(10000),
      compatibility_mode: RunComparisonCompatibilityModeSchema.optional().default('warn'),
    }),
    input_revisions: z.array(RunDataRevisionSchema),
    alignment: RunComparisonAlignmentSchema,
    runs: z.array(RunSummarySchema),
    metrics: z.array(RunComparisonMetricSchema),
    series: z.array(RunComparisonSeriesSchema),
    missing_series: z.array(RunComparisonMissingSeriesSchema),
    warnings: z.array(RunComparisonWarningSchema),
  })
  .superRefine((comparison, ctx) => {
    if (comparison.request.alignment !== comparison.alignment.mode) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['alignment', 'mode'],
        message: 'alignment.mode must match request.alignment',
      });
    }

    const runIds = new Set(comparison.runs.map((run) => run.id));
    const expectedInputRevisions = comparison.request.run_ids.map((runId) => {
      const run = comparison.runs.find((candidate) => candidate.id === runId);
      return run === undefined ? null : { run_id: run.id, data_revision: run.data_revision };
    });
    const inputRevisionsMatch =
      comparison.input_revisions.length === expectedInputRevisions.length &&
      expectedInputRevisions.every((expected, index) => {
        const actual = comparison.input_revisions[index];
        return (
          expected !== null &&
          actual?.run_id === expected.run_id &&
          actual.data_revision === expected.data_revision
        );
      });
    if (!inputRevisionsMatch) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['input_revisions'],
        message: 'input_revisions must match request order and run revisions',
      });
    }
    comparison.series.forEach((series, idx) => {
      if (!runIds.has(series.run_id)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['series', idx, 'run_id'],
          message: 'Series run_id must be present in runs',
        });
      }
    });

    const metricNames = new Set(comparison.metrics.map((metric) => metric.variable_name));
    comparison.series.forEach((series, idx) => {
      if (!metricNames.has(series.variable_name)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['series', idx, 'variable_name'],
          message: 'Series variable_name must be present in metrics',
        });
      }
    });

    comparison.missing_series.forEach((missingSeries, idx) => {
      if (!runIds.has(missingSeries.run_id)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['missing_series', idx, 'run_id'],
          message: 'Missing-series run_id must be present in runs',
        });
      }
    });

    comparison.warnings.forEach((warning, idx) => {
      const runId = typeof warning.detail.run_id === 'string' ? warning.detail.run_id : null;
      const variableName =
        typeof warning.detail.variable_name === 'string' ? warning.detail.variable_name : null;
      if (runId && !runIds.has(runId)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['warnings', idx, 'detail', 'run_id'],
          message: 'Warning run_id must be present in runs',
        });
      }

      if (variableName && !metricNames.has(variableName)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['warnings', idx, 'detail', 'variable_name'],
          message: 'Warning variable_name must be present in metrics',
        });
      }
    });
  });

export const RunDataVariableSchema = z
  .object({
    variable_name: z.string().min(1),
    variable_display_name: z.string().min(1),
    unit: z.string().min(1).nullable().optional(),
    times: z.array(z.number()),
    values: z.array(z.number().nullable()),
    // Optional for the same reason as `RunComparisonSeriesSchema.original_point_count`.
    original_point_count: z.number().int().nonnegative().optional(),
    downsampled: z.boolean().optional(),
  })
  .superRefine((variable, ctx) => {
    if (variable.times.length !== variable.values.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['values'],
        message: `Length (${variable.values.length}) must match times length (${variable.times.length})`,
      });
    }
    variable.times.forEach((time, idx) => {
      const previousTime = variable.times[idx - 1];
      if (previousTime !== undefined && time < previousTime) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['times', idx],
          message: 'Times must be sorted in ascending order',
        });
      }
    });
  });

export const RunDataResponseSchema = z
  .object({
    run_id: z.string().min(1),
    run_name: z.string().min(1),
    data_revision: DataRevisionSchema,
    unified_time: z.array(z.number()),
    variables: z.array(RunDataVariableSchema),
    metadata: z.record(z.string(), z.unknown()).nullable().optional(),
    downsampled: z.boolean().optional(),
    downsample_method: z.literal('minmax').nullable().optional(),
  })
  .superRefine((data, ctx) => {
    data.unified_time.forEach((time, idx) => {
      const previousTime = data.unified_time[idx - 1];
      if (previousTime !== undefined && time <= previousTime) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['unified_time', idx],
          message: 'unified_time must be sorted and unique',
        });
      }
    });

    const unifiedTimes = new Set(data.unified_time);
    data.variables.forEach((variable, idx) => {
      variable.times.forEach((time, timeIdx) => {
        if (!unifiedTimes.has(time)) {
          ctx.addIssue({
            code: z.ZodIssueCode.custom,
            path: ['variables', idx, 'times', timeIdx],
            message: `Time (${time}) must be present in unified_time`,
          });
        }
      });
    });
  });

export const RunEventSummarySchema = z.object({
  id: z.string().min(1),
  event_type: z.string().min(1),
  event_ts_utc: z.string().nullable().optional(),
  time_source: z.string().min(1),
  description: z.string().nullable().optional(),
  created_at: z.string(),
  created_by: z.string().min(1).nullable().optional(),
});

export const RunEventsResponseSchema = z.object({
  run_id: z.string().min(1),
  events: z.array(RunEventSummarySchema),
  total: z.number().int().nonnegative(),
});

/**
 * One phase of a run, as `GET /runs/{id}/phases` returns it.
 *
 * A phase is an interval, and it may be anchored either way round: `start_time_hours` for
 * a run curated as elapsed hours, `start_ts_utc` for one curated by wall clock. Both are
 * optional on the wire, and the reader of this schema is expected to fall back
 * (`backend/app/schemas/runs.py`, `ProcessPhaseRead`).
 */
export const ProcessPhaseSchema = z.object({
  id: z.string().min(1),
  run_id: z.string().min(1),
  phase_type: z.string().min(1),
  start_ts_utc: z.string().nullable().optional(),
  end_ts_utc: z.string().nullable().optional(),
  start_time_hours: z.number().finite().nullable().optional(),
  end_time_hours: z.number().finite().nullable().optional(),
  description: z.string().nullable().optional(),
});

export const ProcessPhaseListResponseSchema = z.object({
  run_id: z.string().min(1),
  phases: z.array(ProcessPhaseSchema),
  total: z.number().int().nonnegative(),
});

// Type exports
export type RunSummary = z.infer<typeof RunSummarySchema>;
export type RunSummaryAggregation = z.infer<typeof RunSummaryAggregationSchema>;
export type RunSummaryQuality = z.infer<typeof RunSummaryQualitySchema>;
export type RunSummarySparkline = z.infer<typeof RunSummarySparklineSchema>;
export type RunSummaryMetricValue = z.infer<typeof RunSummaryMetricValueSchema>;
export type RunSummaryEntry = z.infer<typeof RunSummaryEntrySchema>;
export type RunSummaryColumn = z.infer<typeof RunSummaryColumnSchema>;
export type RunSummaryMetric = z.infer<typeof RunSummaryMetricSchema>;
export type RunSummaryResponse = z.infer<typeof RunSummaryResponseSchema>;
export type RunDetail = z.infer<typeof RunDetailSchema>;
export type RunPatchStatus = z.infer<typeof RunPatchStatusSchema>;
export type RunUpdate = z.input<typeof RunUpdateSchema>;
export type RunListResponse = z.infer<typeof RunListResponseSchema>;
export type RunFacetValue = z.infer<typeof RunFacetValueSchema>;
export type RunFacetBucket = z.infer<typeof RunFacetBucketSchema>;
export type RunFacetField = z.infer<typeof RunFacetFieldSchema>;
export type RunFacets = z.infer<typeof RunFacetsSchema>;
export type RunFacetsResponse = z.infer<typeof RunFacetsResponseSchema>;
export type RunComparisonAlignmentMode = z.infer<typeof RunComparisonAlignmentModeSchema>;
export type RunComparisonQuality = z.infer<typeof RunComparisonQualitySchema>;
export type RunComparisonRequest = z.input<typeof RunComparisonRequestSchema>;
export type ParsedRunComparisonRequest = z.infer<typeof RunComparisonRequestSchema>;
export type RunComparisonAlignment = z.infer<typeof RunComparisonAlignmentSchema>;
export type RunComparisonPoint = z.infer<typeof RunComparisonPointSchema>;
export type RunComparisonSeries = z.infer<typeof RunComparisonSeriesSchema>;
export type RunComparisonMetric = z.infer<typeof RunComparisonMetricSchema>;
export type RunComparisonMissingSeries = z.infer<typeof RunComparisonMissingSeriesSchema>;
export type RunComparisonWarningCode = z.infer<typeof RunComparisonWarningCodeSchema>;
export type RunComparisonWarning = z.infer<typeof RunComparisonWarningSchema>;
export type RunComparisonResponse = z.infer<typeof RunComparisonResponseSchema>;
export type RunDataVariable = z.infer<typeof RunDataVariableSchema>;
export type RunDataResponse = z.infer<typeof RunDataResponseSchema>;
export type RunEventSummary = z.infer<typeof RunEventSummarySchema>;
export type RunEventsResponse = z.infer<typeof RunEventsResponseSchema>;
export type ProcessPhase = z.infer<typeof ProcessPhaseSchema>;
export type ProcessPhaseListResponse = z.infer<typeof ProcessPhaseListResponseSchema>;
