import { z } from 'zod';
import { DataRevisionSchema } from './common.schema';
import { ResolutionStatusSchema } from './file-upload.schema';

export const IngestionResultSchema = z.object({
  file_id: z.string().nullable().optional(),
  run_id: z.string().min(1),
  data_revision: DataRevisionSchema,
  filename: z.string(),
  rows_processed: z.number().int().nonnegative(),
  columns_detected: z.array(z.string()),
  time_ranges: z.record(z.string(), z.array(z.number())),
  resolution_status: ResolutionStatusSchema,
  skipped_measurements: z.array(z.string()).default([]),
  warnings: z.array(z.string()).default([]),
});

export const IngestionJobDetailSchema = z.object({
  id: z.string().min(1),
  data_source_id: z.string().min(1),
  run_id: z.string().min(1),
  filename: z.string().nullable().optional(),
  status: z.string().min(1),
  actor: z.string().nullable().optional(),
  current_step: z.string().nullable().optional(),
  step_details: z.record(z.string(), z.unknown()).default({}),
  failure_kind: z.string().nullable().optional(),
  error_code: z.string().nullable().optional(),
  safe_error_message: z.string().nullable().optional(),
  retry_allowed: z.boolean().default(false),
  result: IngestionResultSchema.nullable().optional(),
  job_attempt: z.number().int().nonnegative(),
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
  status: z.string().min(1),
  current_step: z.string().nullable().optional(),
  created_at: z.string(),
  completed_at: z.string().nullable().optional(),
});

export const IngestionJobListItemSchema = z.object({
  id: z.string().min(1),
  data_source_id: z.string().min(1),
  status: z.string().min(1),
  // Display-only strings are left unconstrained: no column behind them is CHECKed for
  // emptiness, and one empty value would reject the whole page rather than one row.
  current_step: z.string().nullable().optional(),
  created_at: z.string(),
  completed_at: z.string().nullable().optional(),
  run_id: z.string().min(1),
  run_name: z.string(),
  // Null whenever the job's data source has no uploaded file — a non-CSV source such as an
  // API or historian import, or a file cleared by the SET NULL foreign key.
  filename: z.string().nullable().optional(),
  file_size_bytes: z.number().int().nonnegative().nullable().optional(),
  // Curated measurements this job landed. Zero means the file produced nothing, which is
  // a different answer from null — no file to count against at all.
  row_count: z.number().int().nonnegative().nullable().optional(),
});

export const IngestionJobListResponseSchema = z.object({
  jobs: z.array(IngestionJobListItemSchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
  has_more: z.boolean(),
});

export type IngestionJobListItem = z.infer<typeof IngestionJobListItemSchema>;
export type IngestionJobListResponse = z.infer<typeof IngestionJobListResponseSchema>;
export type IngestionJobDetail = z.infer<typeof IngestionJobDetailSchema>;
export type IngestionResult = z.infer<typeof IngestionResultSchema>;
export type IngestionAcceptedResponse = z.infer<typeof IngestionAcceptedResponseSchema>;
