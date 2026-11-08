import { z } from 'zod';
import { CountSchema, DataRevisionSchema } from './common.schema';
import { ResolutionStatusSchema } from './file-upload.schema';
import { IngestionJobStatusSchema } from './ingestion-status.schema';
import { BoundUploadDestinationSchema } from './upload-destination.schema';

export const IngestionJobKindSchema = z.enum([
  'ingest',
  'reprocess',
  'remap_metric',
  'reverse_remap',
  'assay',
]);

export const IngestionJobOriginSchema = z.enum(['upload', 'curation']);

const IngestionResultSchema = z.object({
  file_id: z.string().nullable().optional(),
  run_id: z.string().min(1),
  data_revision: DataRevisionSchema,
  filename: z.string(),
  rows_processed: CountSchema,
  columns_detected: z.array(z.string()),
  time_ranges: z.record(z.string(), z.array(z.number())),
  resolution_status: ResolutionStatusSchema,
  skipped_measurements: z.array(z.string()).default([]),
  warnings: z.array(z.string()).default([]),
  // Present only on a job queued into a planned unit whose binding published with the result.
  destination: BoundUploadDestinationSchema.nullable().optional(),
});

export const IngestionJobDetailSchema = z.object({
  id: z.string().min(1),
  data_source_id: z.string().min(1),
  run_id: z.string().min(1),
  filename: z.string().nullable().optional(),
  status: IngestionJobStatusSchema,
  actor: z.string().nullable().optional(),
  current_step: z.string().nullable().optional(),
  step_details: z.record(z.string(), z.unknown()).default({}),
  failure_kind: z.string().nullable().optional(),
  error_code: z.string().nullable().optional(),
  safe_error_message: z.string().nullable().optional(),
  retry_allowed: z.boolean().default(false),
  result: IngestionResultSchema.nullable().optional(),
  curation_action_id: z.string().nullable().optional(),
  job_attempt: CountSchema,
  last_error_at: z.string().nullable().optional(),
  started_at: z.string().nullable().optional(),
  completed_at: z.string().nullable().optional(),
  created_at: z.string(),
  updated_at: z.string(),
});

export const IngestionAcceptedResponseSchema = z.object({
  id: z.string().min(1),
  data_source_id: z.string().min(1),
  run_id: z.string().min(1),
  status: IngestionJobStatusSchema,
  current_step: z.string().nullable().optional(),
  created_at: z.string(),
  completed_at: z.string().nullable().optional(),
});

const RunIngestionJobSchema = z.object({
  id: z.string().min(1),
  data_source_id: z.string().min(1),
  status: IngestionJobStatusSchema,
  current_step: z.string().nullable().optional(),
  created_at: z.string(),
  completed_at: z.string().nullable().optional(),
});

export const RunIngestionHistoryResponseSchema = z.object({
  run_id: z.string().min(1),
  jobs: z.array(RunIngestionJobSchema),
});

const IngestionJobListItemSchema = z.object({
  id: z.string().min(1),
  data_source_id: z.string().min(1),
  status: IngestionJobStatusSchema,
  // No `min(1)` on display-only strings: no column behind them is CHECKed for emptiness.
  current_step: z.string().nullable().optional(),
  created_at: z.string(),
  completed_at: z.string().nullable().optional(),
  run_id: z.string().min(1),
  run_name: z.string(),
  // Null when the data source has no uploaded file (API import, or cleared by SET NULL).
  filename: z.string().nullable().optional(),
  file_size_bytes: CountSchema.nullable().optional(),
  // Persisted statistics of this job; null means the step has no recorded count.
  row_count: CountSchema.nullable().optional(),
  rows_processed: CountSchema.nullable().optional(),
  samples_created: CountSchema.nullable().optional(),
  assay_results_created: CountSchema.nullable().optional(),
});

export const IngestionJobListResponseSchema = z.object({
  jobs: z.array(IngestionJobListItemSchema),
  total: CountSchema,
  limit: z.number().int().positive(),
  offset: CountSchema,
  has_more: z.boolean(),
});

export type IngestionJobListItem = z.infer<typeof IngestionJobListItemSchema>;
export type IngestionJobListResponse = z.infer<typeof IngestionJobListResponseSchema>;
export type IngestionJobKind = z.infer<typeof IngestionJobKindSchema>;
export type IngestionJobOrigin = z.infer<typeof IngestionJobOriginSchema>;
export type RunIngestionHistoryResponse = z.infer<typeof RunIngestionHistoryResponseSchema>;
export type IngestionJobDetail = z.infer<typeof IngestionJobDetailSchema>;
export type IngestionAcceptedResponse = z.infer<typeof IngestionAcceptedResponseSchema>;
