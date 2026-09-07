import {
  ObservationOriginSchema,
  SeriesDescriptorSchema,
  SeriesIdSchema,
  SeriesRepresentationSchema,
} from './series.schema';
import { MeasurementCategorySchema } from './metrics.schema';
import { SampleReadSchema, AssayResultReadSchema } from './samples.schema';
import { z } from 'zod';
import { RunStatus } from '../../features/runs/types';
import {
  DatetimeSchema,
  DataRevisionSchema,
  QualitySchema,
  RunDataRevisionSchema,
} from './common.schema';

export const MAX_COMPARISON_RUNS = 12;
export const RunOriginKindSchema = z.enum(['declared', 'derived']);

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

/** Mirrors the server allowlist (`RunSortField`, `backend/app/schemas/runs.py`); anything else is a 422. */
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
  origin_ts_utc: DatetimeSchema.nullable().optional(),
  origin_kind: RunOriginKindSchema.nullable().optional(),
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
  // Optional, not normalised to null like `seed`: display-only, and fixtures and older
  // servers omit it.
  duration_hours: z.number().nonnegative().finite().nullable().optional(),
});

/**
 * The wire key is `metadata`: `RunDetail.run_metadata` carries `alias="metadata"` and FastAPI
 * serializes by alias, so reading `run_metadata` here yields `undefined` (#539).
 */
export const RunDetailSchema = z
  .object({
    id: z.string().min(1),
    name: z.string().min(1),
    description: z.string().min(1).nullable().optional(),
    status: z.nativeEnum(RunStatus),
    data_revision: DataRevisionSchema,
    catalog_fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
    timezone: z.string().min(1).nullable().optional(),
    origin_ts_utc: DatetimeSchema.nullable(),
    origin_kind: RunOriginKindSchema.nullable(),
    run_start_ts_utc: z.string().nullable().optional(),
    run_end_ts_utc: z.string().nullable().optional(),
    metadata: z.record(z.string(), z.unknown()).nullable().optional(),
    experiment_id: z.string().min(1).nullable().optional(),
    created_at: z.string(),
    updated_at: z.string(),
  })
  .transform(({ metadata, ...run }) => ({ ...run, run_metadata: metadata ?? null }));

/** Mirrors `RunPatchStatus` (`backend/app/schemas/runs.py`): `archived` is set by DELETE, not PATCH. */
export const RunPatchStatusSchema = z.enum(['draft', 'running', 'completed']);

/**
 * Mirrors `RunUpdate` (`backend/app/schemas/runs.py`). `description: null` clears the field;
 * `""` would come back and fail `RunDetailSchema`'s `min(1)`.
 */
export const RunUpdateSchema = z
  .object({
    // Trim before measuring: the parsed body is what is sent, and the server applies
    // `max_length=255` to the trimmed string.
    name: z.string().trim().max(255).min(1).optional(),
    description: z.string().min(1).nullable().optional(),
    status: RunPatchStatusSchema.optional(),
    origin_ts_utc: DatetimeSchema.optional(),
  })
  .strict()
  // `Object.values`, not `Object.keys`: zod keeps an explicitly-undefined key and
  // `JSON.stringify` drops it, so `{ name: undefined }` would PATCH `{}`.
  .refine((body) => Object.values(body).some((value) => value !== undefined), {
    message: 'at least one run field must be provided',
  });

export const RunListResponseSchema = z.object({
  runs: z.array(RunSummarySchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
});

/** `last` is the value at the largest curated time, not the largest value. */
export const RunSummaryAggregationSchema = z.enum(['last', 'mean', 'min', 'max']);

// Both mirror the summary route's caps; a larger request is a 422.
export const MAX_SUMMARY_RUNS = 50;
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

export const RunSummaryUnavailableReasonSchema = z.enum([
  'multiple_series',
  'no_eligible_series',
  'no_numeric_measurements',
]);

export const RunSummaryMetricValueSchema = z.object({
  series_count: z.number().int().nonnegative(),
  unavailable_reason: RunSummaryUnavailableReasonSchema.nullable(),
  excluded_observation_count: z.number().int().nonnegative(),
  code: z.string().min(1),
  aggregation: RunSummaryAggregationSchema,
  value: z.number().finite().nullable().optional(),
  unit: z.string().min(1).nullable().optional(),
});

export const RunSummaryEntrySchema = z.object({
  sparkline_series_count: z.number().int().nonnegative(),
  sparkline_unavailable_reason: RunSummaryUnavailableReasonSchema.nullable(),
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
  // Null when the runs on the page disagree on the unit.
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
  // Runs the caller cannot see are omitted, so this can be shorter than the ids sent.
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
export const RunComparisonSeriesFrameSchema = z.enum([
  'anchor_relative',
  'run_relative',
  'absolute',
]);
export const RunComparisonMissingReasonSchema = z.enum([
  'no_numeric_measurements',
  'missing_anchor',
  'missing_absolute_timestamps',
  'ineligible_observations',
]);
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
  series_representation: SeriesRepresentationSchema,
  expected_revisions: z
    .array(z.object({ run_id: z.string().uuid(), expected_data_revision: DataRevisionSchema }))
    .nullish(),
  expected_catalog_fingerprint: z
    .string()
    .regex(/^[0-9a-f]{64}$/)
    .nullish(),
  run_ids: z.array(z.string().uuid()).min(1).max(MAX_COMPARISON_RUNS),
  metrics: z.array(z.string().trim().min(1)).min(1).nullable().optional(),
  alignment: RunComparisonAlignmentModeSchema.optional(),
  max_points_per_series: z.number().int().min(10).max(10000).optional(),
  quality: z.array(QualitySchema).min(1).nullable().optional(),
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
  observation_origin: ObservationOriginSchema,
  time_hours: z.number(),
  ts_utc: z.string().datetime().nullable().optional(),
  value: z.number(),
  quality: QualitySchema,
});

export const RunComparisonSeriesSchema = z
  .object({
    run_id: z.string().uuid(),
    series_id: SeriesIdSchema,
    acquisition_id: z.string().uuid(),
    descriptor: SeriesDescriptorSchema,
    variable_name: z.string().min(1),
    variable_display_name: z.string().min(1),
    unit: z.string().min(1).nullable().optional(),
    points: z.array(RunComparisonPointSchema),
    median_interval_hours: z.number().finite().positive().nullable(),
    gap_after: z.array(z.boolean()),
    point_count: z.number().int().nonnegative(),
    // Optional: servers predating per-variable downsampling send none.
    original_point_count: z.number().int().nonnegative().optional(),
    downsampled: z.boolean(),
    frame: RunComparisonSeriesFrameSchema,
    anchor_event_type: z.string().min(1).nullable().optional(),
  })
  .superRefine((series, ctx) => {
    if (
      series.acquisition_id !== series.descriptor.acquisition.id ||
      series.run_id !== series.descriptor.acquisition.run_id
    ) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['descriptor'],
        message: 'Series run and acquisition IDs must match its descriptor.',
      });
    }
    if (
      series.frame !== series.descriptor.view.frame ||
      (series.anchor_event_type ?? null) !== series.descriptor.view.anchor_event_type
    ) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['descriptor', 'view'],
        message: 'Series frame must match its view descriptor.',
      });
    }
    if ((series.frame === 'anchor_relative') !== Boolean(series.anchor_event_type)) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['anchor_event_type'],
        message: 'anchor_event_type is set when and only when frame is anchor_relative',
      });
    }
    if (series.point_count !== series.points.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['point_count'],
        message: `point_count (${series.point_count}) must match points length (${series.points.length})`,
      });
    }
    if (series.gap_after.length !== series.points.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['gap_after'],
        message: `Length (${series.gap_after.length}) must match points length (${series.points.length})`,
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
  measurement_category: MeasurementCategorySchema.nullable().optional(),
  variable_name: z.string().min(1),
  variable_display_name: z.string().min(1),
  units: z.array(z.string().min(1)),
  run_ids: z.array(z.string().uuid()),
});

export const RunComparisonMissingSeriesSchema = z.object({
  descriptor: SeriesDescriptorSchema.nullable(),
  run_id: z.string().uuid(),
  variable_name: z.string().min(1),
  reason: RunComparisonMissingReasonSchema,
});

// An unknown code parses and renders as itself: the warning list is open-ended for readers,
// so a code this build predates must not fail the whole response (`docs/contracts/run-comparison.md`,
// amendments 2026-08-23 and 2026-08-30). `reason` and `frame` stay strict; both are closed.
const RunComparisonWarningCodeValueSchema = z.union([
  RunComparisonWarningCodeSchema,
  z
    .string()
    .min(1)
    .transform((code) => code as RunComparisonWarningCode),
]);

export const RunComparisonWarningSchema = z.object({
  code: RunComparisonWarningCodeValueSchema,
  message: z.string().min(1),
  detail: z.record(z.string(), z.unknown()).default({}),
});

export const RunQualityExclusionSchema = z.object({
  descriptor: SeriesDescriptorSchema,
  run_id: z.string(),
  variable_name: z.string(),
  unit: z.string().nullable(),
  quality: QualitySchema,
  count: z.number().int().positive(),
});

export const RunEligibilityExclusionSchema = z.object({
  run_id: z.string().uuid(),
  acquisition_id: z.string().uuid().nullable(),
  measurement_type_id: z.string().uuid().nullable(),
  variable_name: z.string().nullable(),
  unit_id: z.string().uuid().nullable(),
  unit: z.string().nullable(),
  ineligibility_reason: z.enum([
    'acquisition_unresolved',
    'metric_identity_unresolved',
    'observation_withheld',
    'evidence_unresolved',
    'unit_provenance_missing',
    'metric_lineage_mismatch',
    'unit_lineage_mismatch',
    'reported_unit_unresolved',
    'reported_unit_incompatible',
    'reported_unit_missing',
    'canonical_unit_missing',
    'source_unit_assumed',
    'unit_evidence_unreviewed',
  ]),
  count: z.number().int().positive(),
});
export type RunEligibilityExclusion = z.infer<typeof RunEligibilityExclusionSchema>;

export type RunQualityExclusion = z.infer<typeof RunQualityExclusionSchema>;

export const RunEventSummarySchema = z.object({
  id: z.string().min(1),
  event_type: z.string().min(1),
  event_ts_utc: z.string().nullable().optional(),
  time_source: z.string().min(1),
  description: z.string().nullable().optional(),
  created_at: z.string(),
  created_by: z.string().min(1).nullable().optional(),
});

export const RunComparisonResponseSchema = z
  .object({
    series_representation: SeriesRepresentationSchema,
    fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
    catalog_fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
    request: RunComparisonRequestSchema.extend({
      alignment: RunComparisonAlignmentModeSchema,
      max_points_per_series: z.number().int().min(10).max(10000),
      compatibility_mode: RunComparisonCompatibilityModeSchema.optional().default('warn'),
    }),
    input_revisions: z.array(RunDataRevisionSchema),
    events: z.record(z.string(), z.array(RunEventSummarySchema)),
    alignment: RunComparisonAlignmentSchema,
    runs: z.array(RunSummarySchema),
    metrics: z.array(RunComparisonMetricSchema),
    series: z.array(RunComparisonSeriesSchema),
    missing_series: z.array(RunComparisonMissingSeriesSchema),
    warnings: z.array(RunComparisonWarningSchema),
    quality_filter: z.array(QualitySchema).min(1),
    quality_exclusions: z.array(RunQualityExclusionSchema),
    eligibility_exclusions: z.array(RunEligibilityExclusionSchema),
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
    const pinned = comparison.request.expected_revisions;
    if (
      pinned &&
      (pinned.length !== comparison.input_revisions.length ||
        pinned.some((expected, index) => {
          const actual = comparison.input_revisions[index];
          return (
            actual?.run_id !== expected.run_id ||
            actual.data_revision !== expected.expected_data_revision
          );
        }))
    ) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['input_revisions'],
        message: 'input_revisions must match expected revisions',
      });
    }
    if (
      comparison.request.expected_catalog_fingerprint != null &&
      comparison.request.expected_catalog_fingerprint !== comparison.catalog_fingerprint
    ) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['catalog_fingerprint'],
        message: 'catalog fingerprint must match the expected catalog',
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
    series_id: SeriesIdSchema,
    acquisition_id: z.string().uuid(),
    descriptor: SeriesDescriptorSchema,
    variable_name: z.string().min(1),
    variable_display_name: z.string().min(1),
    unit: z.string().min(1).nullable().optional(),
    times: z.array(z.number()),
    observation_origins: z.array(ObservationOriginSchema),
    values: z.array(z.number().nullable()),
    qualities: z.array(QualitySchema),
    median_interval_hours: z.number().finite().positive().nullable(),
    gap_after: z.array(z.boolean()),
    // Optional for the same reason as `RunComparisonSeriesSchema.original_point_count`.
    original_point_count: z.number().int().nonnegative().optional(),
    downsampled: z.boolean().optional(),
  })
  .superRefine((variable, ctx) => {
    if (variable.acquisition_id !== variable.descriptor.acquisition.id) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['acquisition_id'],
        message: 'acquisition_id must match its descriptor.',
      });
    }
    if (variable.times.length !== variable.observation_origins.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['observation_origins'],
        message: 'Every returned point requires its observation origin.',
      });
    }
    if (variable.times.length !== variable.values.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['values'],
        message: `Length (${variable.values.length}) must match times length (${variable.times.length})`,
      });
    }
    if (variable.times.length !== variable.qualities.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['qualities'],
        message: `Length (${variable.qualities.length}) must match times length (${variable.times.length})`,
      });
    }
    if (variable.times.length !== variable.gap_after.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['gap_after'],
        message: `Length (${variable.gap_after.length}) must match times length (${variable.times.length})`,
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

/** Mirrors `RunDataDuplicateTime` (`backend/app/schemas/runs.py`). */
export const RunDataDuplicateTimeSchema = z.object({
  metric: z.string().min(1),
  time_hours: z.number(),
  row_indexes: z.array(z.number().int().nonnegative()),
});

/** Mirrors `RunDataUnresolvedUnit` (`backend/app/schemas/runs.py`). */
export const RunDataUnresolvedUnitSchema = z.object({
  column_name: z.string().min(1),
  unit_symbol: z.string().nullable().optional(),
  row_count: z.number().int().positive(),
  reason: z.enum(['unresolved', 'incompatible']).default('unresolved'),
});

/** Mirrors `RunDataWarning` (`backend/app/schemas/runs.py`). */
export const RunDataWarningSchema = z.object({
  code: z.enum(['duplicate_timestamp', 'unit_unresolved', 'unit_mismatch']),
  message: z.string().min(1),
  count: z.number().int().positive(),
  detail: z.array(
    z.union([
      RunDataDuplicateTimeSchema,
      RunDataUnresolvedUnitSchema,
      z.object({ metric: z.string(), units: z.array(z.string().nullable()) }),
    ])
  ),
});

export const RunEventsResponseSchema = z.object({
  run_id: z.string().min(1),
  events: z.array(RunEventSummarySchema),
  total: z.number().int().nonnegative(),
});

/**
 * Anchored by `start_time_hours` (elapsed) or `start_ts_utc` (wall clock); both are optional
 * on the wire and readers fall back between them (`ProcessPhaseRead`).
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

export const RunDataResponseSchema = z
  .object({
    series_representation: SeriesRepresentationSchema,
    run_id: z.string().min(1),
    data_revision: DataRevisionSchema,
    metric_definitions: z.array(
      z.object({ code: z.string(), measurement_category: MeasurementCategorySchema.nullable() })
    ),
    catalog_fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
    samples: z.array(SampleReadSchema),
    assay_results: z.array(
      AssayResultReadSchema.extend({
        acquisition_id: z.string().uuid(),
        descriptor: SeriesDescriptorSchema,
        observation_origin: ObservationOriginSchema,
      })
    ),
    sample_total: z.number().int().nonnegative(),
    assay_result_total: z.number().int().nonnegative(),
    assay_projection_count: z.number().int().nonnegative(),
    assay_eligibility_exclusions: z.array(RunEligibilityExclusionSchema),
    assay_quality_exclusions: z.array(RunQualityExclusionSchema),
    events: z.array(RunEventSummarySchema),
    phases: z.array(ProcessPhaseSchema),
    origin_ts_utc: DatetimeSchema.nullable(),
    origin_kind: RunOriginKindSchema.nullable(),
    unified_time: z.array(z.number()),
    variables: z.array(RunDataVariableSchema),
    quality_filter: z.array(QualitySchema).min(1),
    quality_exclusions: z.array(RunQualityExclusionSchema),
    eligibility_exclusions: z.array(RunEligibilityExclusionSchema),
    downsampled: z.boolean().optional(),
    downsample_method: z.literal('minmax').nullable().optional(),
    warnings: z.array(RunDataWarningSchema),
  })
  .superRefine((data, ctx) => {
    if ((data.origin_ts_utc === null) !== (data.origin_kind === null)) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['origin_kind'],
        message: 'origin_ts_utc and origin_kind must be set or null together',
      });
    }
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

    data.assay_results.forEach((result, index) => {
      if (result.descriptor.view.frame !== 'run_relative') {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['assay_results', index, 'descriptor', 'view', 'frame'],
          message: 'Run assay snapshots require a run-relative view.',
        });
      }
      if (
        result.run_id !== data.run_id ||
        result.descriptor.acquisition.run_id !== data.run_id ||
        result.acquisition_id !== result.descriptor.acquisition.id ||
        result.descriptor.catalog_fingerprint !== data.catalog_fingerprint
      ) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['assay_results', index, 'descriptor'],
          message: 'An assay descriptor must belong to this acquisition, run and catalog snapshot.',
        });
      }
    });
    const unifiedTimes = new Set(data.unified_time);
    data.variables.forEach((variable, idx) => {
      if (
        variable.descriptor.acquisition.run_id !== data.run_id ||
        variable.descriptor.catalog_fingerprint !== data.catalog_fingerprint
      ) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['variables', idx, 'descriptor'],
          message: 'A variable descriptor must belong to this run and catalog snapshot.',
        });
      }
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

export type RunSummaryUnavailableReason = z.infer<typeof RunSummaryUnavailableReasonSchema>;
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
export type RunComparisonRequest = z.input<typeof RunComparisonRequestSchema>;
export type ParsedRunComparisonRequest = z.infer<typeof RunComparisonRequestSchema>;
export type RunComparisonAlignment = z.infer<typeof RunComparisonAlignmentSchema>;
export type RunComparisonPoint = z.infer<typeof RunComparisonPointSchema>;
export type RunComparisonSeries = z.infer<typeof RunComparisonSeriesSchema>;
export type RunComparisonMetric = z.infer<typeof RunComparisonMetricSchema>;
export type RunComparisonMissingSeries = z.infer<typeof RunComparisonMissingSeriesSchema>;
export type RunComparisonMissingReason = z.infer<typeof RunComparisonMissingReasonSchema>;
export type RunComparisonSeriesFrame = z.infer<typeof RunComparisonSeriesFrameSchema>;
export type RunComparisonWarningCode = z.infer<typeof RunComparisonWarningCodeSchema>;
export type RunComparisonWarning = z.infer<typeof RunComparisonWarningSchema>;
export type RunComparisonResponse = z.infer<typeof RunComparisonResponseSchema>;
export type RunDataVariable = z.infer<typeof RunDataVariableSchema>;
export type RunDataResponse = z.infer<typeof RunDataResponseSchema>;
export type RunDataWarning = z.infer<typeof RunDataWarningSchema>;
export type RunDataUnresolvedUnit = z.infer<typeof RunDataUnresolvedUnitSchema>;
export type RunEventSummary = z.infer<typeof RunEventSummarySchema>;
export type RunEventsResponse = z.infer<typeof RunEventsResponseSchema>;
export type ProcessPhase = z.infer<typeof ProcessPhaseSchema>;
export type ProcessPhaseListResponse = z.infer<typeof ProcessPhaseListResponseSchema>;
