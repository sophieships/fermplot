import { z } from 'zod';
import { DatetimeSchema, JsonValueSchema, UuidSchema } from './common.schema';
import { RevisionSchema } from './experiments.schema';

/** `SCREENING_LIMITS` in `backend/app/core/capabilities.py`. */
export const SCREENING_MAX_FILE_BYTES = 16 * 1024 * 1024;
export const SCREENING_MAX_ROWS = 500;
export const SCREENING_MAX_MAPPED_METRICS = 12;
export const SCREENING_REPORTED_PROBLEMS = 100;

export const ScreeningModeSchema = z.enum(['culture_endpoint:v1', 'sample_assay:v1']);
export const PlateFormatSchema = z.enum(['96', '384']);
export const ScreeningQualitySchema = z.enum(['good', 'suspect', 'bad']);
export const ScreeningStateSchema = z.enum([
  'previewed',
  'queued',
  'running',
  'published',
  'failed',
]);
export const CultureWellStateSchema = z.enum([
  'unoccupied',
  'planned_unexecuted',
  'executed_no_result',
  'executed_with_result',
]);

const DigestSchema = z.string().regex(/^[0-9a-f]{64}$/);

// `batch_etag` in `backend/app/services/screening_imports.py`.
export const BatchEtagSchema = z
  .string()
  .regex(/^"screening_import:[0-9a-fA-F-]{36}:(0|[1-9][0-9]*)"$/);

/**
 * Columns the parser owns in each mode. A mapping that claims one is refused before any
 * byte is read (`ScreeningMapping.__post_init__`), so the picker never offers them.
 */
export const CULTURE_RESERVED_COLUMNS = [
  'plate_key',
  'well',
  'sample_code',
  'run_name',
  'sample_time_hours',
  'sample_ts_utc',
  'run_origin_ts_utc',
] as const;
export const ASSAY_RESERVED_COLUMNS = [
  'sample_id',
  'assay_plate_key',
  'well',
  'technical_replicate_id',
  'acquisition_label',
  'acquisition_ts_utc',
] as const;
export const CULTURE_REQUIRED_COLUMNS = ['plate_key', 'well', 'sample_code'] as const;
export const ASSAY_REQUIRED_COLUMNS = [
  'sample_id',
  'assay_plate_key',
  'well',
  'technical_replicate_id',
] as const;

export const ScreeningColumnInputSchema = z
  .object({
    column: z.string().min(1).max(120),
    measurement_type_id: UuidSchema,
    unit_id: UuidSchema.nullable(),
  })
  .strict();

const MappingBaseShape = {
  plate_format: PlateFormatSchema,
  columns: z.array(ScreeningColumnInputSchema).min(1).max(SCREENING_MAX_MAPPED_METRICS),
  timezone: z.string().max(64).nullable(),
  method: z.string().max(100).nullable(),
  quality: ScreeningQualitySchema,
};

export const ScreeningMappingSchema = z
  .discriminatedUnion('mode', [
    z.object({ mode: z.literal('culture_endpoint:v1'), ...MappingBaseShape }).strict(),
    z.object({ mode: z.literal('sample_assay:v1'), ...MappingBaseShape }).strict(),
  ])
  .superRefine((value, context) => {
    const names = value.columns.map((column) => column.column.trim().toLowerCase());
    if (new Set(names).size !== names.length)
      context.addIssue({ code: 'custom', path: ['columns'], message: 'Map each column once.' });
    const reserved: readonly string[] =
      value.mode === 'culture_endpoint:v1' ? CULTURE_RESERVED_COLUMNS : ASSAY_RESERVED_COLUMNS;
    const claimed = names.filter((name) => reserved.includes(name));
    if (claimed.length > 0)
      context.addIssue({
        code: 'custom',
        path: ['columns'],
        message: `The parser owns ${claimed.join(', ')}; a mapping cannot claim it as a metric.`,
      });
  });

export const ScreeningCommitRequestSchema = z
  .object({
    mode: ScreeningModeSchema,
    manifest_digest: DigestSchema,
    expected_record_revision: RevisionSchema,
    expected_context_revision: RevisionSchema,
  })
  .strict();

export const ScreeningProblemSchema = z
  .object({
    code: z.string().min(1),
    message: z.string(),
    row: z.number().int().nullable(),
    column: z.string().nullable(),
    value: z.string().nullable(),
  })
  .strict();

export const PlateCellSchema = z
  .object({
    plate_key: z.string(),
    well: z.string(),
    state: CultureWellStateSchema,
    unit_id: UuidSchema.nullable(),
    run_id: UuidSchema.nullable(),
  })
  .strict();

export const ScreeningPreviewSchema = z
  .object({
    batch_id: UuidSchema.nullable(),
    experiment_id: UuidSchema,
    mode: ScreeningModeSchema,
    plate_format: PlateFormatSchema,
    parser_version: z.string(),
    state: ScreeningStateSchema.nullable(),
    file_sha256: DigestSchema,
    byte_length: z.number().int().nonnegative(),
    mapping_digest: DigestSchema,
    manifest_digest: DigestSchema,
    row_count: z.number().int().nonnegative(),
    mapped_metric_count: z.number().int().nonnegative(),
    problem_total: z.number().int().nonnegative(),
    problems: z.array(ScreeningProblemSchema),
    plate: z.array(PlateCellSchema),
    expected_record_revision: RevisionSchema,
    expected_context_revision: RevisionSchema,
    expires_at: DatetimeSchema.nullable(),
    etag: BatchEtagSchema.nullable(),
  })
  .strict();

export const ScreeningBatchSchema = z
  .object({
    id: UuidSchema,
    experiment_id: UuidSchema,
    mode: ScreeningModeSchema,
    plate_format: PlateFormatSchema,
    parser_version: z.string(),
    state: ScreeningStateSchema,
    file_sha256: DigestSchema,
    byte_length: z.number().int().nonnegative(),
    mapping_digest: DigestSchema,
    manifest_digest: DigestSchema,
    result_digest: DigestSchema.nullable(),
    row_count: z.number().int().nonnegative(),
    mapped_metric_count: z.number().int().nonnegative(),
    problem_count: z.number().int().nonnegative(),
    failure_code: z.string().nullable(),
    failure_detail: z.record(z.string(), JsonValueSchema).nullable(),
    control_revision: RevisionSchema,
    etag: BatchEtagSchema,
    expires_at: DatetimeSchema,
    created_at: DatetimeSchema,
    committed_at: DatetimeSchema.nullable(),
    published_at: DatetimeSchema.nullable(),
  })
  .strict();

/** `manifest` in `publish_batch`: reference-only identities, never observation values. */
export const ScreeningManifestSchema = z
  .object({
    schema_version: z.number().int().positive(),
    batch_id: UuidSchema,
    experiment_id: UuidSchema,
    mode: ScreeningModeSchema,
    file_sha256: DigestSchema,
    mapping_digest: DigestSchema,
    manifest_digest: DigestSchema,
    parser_version: z.string(),
    counts: z
      .object({
        rows: z.number().int().nonnegative(),
        runs_created: z.number().int().nonnegative(),
        runs_affected: z.number().int().nonnegative(),
        samples: z.number().int().nonnegative(),
        acquisitions: z.number().int().nonnegative(),
        assay_results: z.number().int().nonnegative(),
      })
      .strict(),
    run_revisions: z.array(
      z.object({ run_id: UuidSchema, data_revision: RevisionSchema }).strict()
    ),
    study: z
      .object({
        record_revision: RevisionSchema.optional(),
        context_revision: RevisionSchema.optional(),
      })
      .strict(),
    items: z.array(
      z
        .object({
          source_row_number: z.number().int().positive(),
          plate_key: z.string(),
          well: z.string(),
          run_id: UuidSchema,
          sample_id: UuidSchema,
          acquisition_id: UuidSchema,
          data_source_id: UuidSchema,
        })
        .strict()
    ),
  })
  .strict();

export const ScreeningResultSchema = z
  .object({
    batch_id: UuidSchema,
    result_digest: DigestSchema,
    published_at: DatetimeSchema,
    manifest: ScreeningManifestSchema,
  })
  .strict();

export type ScreeningMode = z.infer<typeof ScreeningModeSchema>;
export type PlateFormat = z.infer<typeof PlateFormatSchema>;
export type ScreeningQuality = z.infer<typeof ScreeningQualitySchema>;
export type ScreeningState = z.infer<typeof ScreeningStateSchema>;
export type CultureWellState = z.infer<typeof CultureWellStateSchema>;
export type ScreeningColumnInput = z.infer<typeof ScreeningColumnInputSchema>;
export type ScreeningMapping = z.infer<typeof ScreeningMappingSchema>;
export type ScreeningCommitRequest = z.infer<typeof ScreeningCommitRequestSchema>;
export type ScreeningProblem = z.infer<typeof ScreeningProblemSchema>;
export type PlateCell = z.infer<typeof PlateCellSchema>;
export type ScreeningPreview = z.infer<typeof ScreeningPreviewSchema>;
export type ScreeningBatch = z.infer<typeof ScreeningBatchSchema>;
export type ScreeningResult = z.infer<typeof ScreeningResultSchema>;
