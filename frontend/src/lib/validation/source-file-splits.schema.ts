import { z } from 'zod';
import { CountSchema, DatetimeSchema, JsonValueSchema, UuidSchema } from './common.schema';
import { IngestionJobStatusSchema } from './ingestion-status.schema';
import { UploadDestinationSchema } from './upload-destination.schema';

/** One series and exactly one place it is read into. */
const SplitRowBodySchema = z.union([
  z.object({ series: z.string(), run_id: UuidSchema }).strict(),
  z.object({ series: z.string(), destination: UploadDestinationSchema }).strict(),
  z.object({ series: z.string(), new_run_name: z.string() }).strict(),
]);

export const SourceFileSplitBodySchema = z.object({
  layout_profile: z.record(z.string(), JsonValueSchema),
  timezone: z.string().nullable(),
  rows: z.array(SplitRowBodySchema),
  experiment_etags: z.record(UuidSchema, z.string()),
});

export const SourceFileSplitReceiptSchema = z.object({
  receipt_id: UuidSchema,
  operation: z.literal('source_files.split'),
  idempotency_key: z.string().min(1),
  status_code: z.number().int(),
  committed_at: DatetimeSchema,
  result: z.object({ kind: z.literal('source_file_split'), id: UuidSchema }).strict(),
});

const SplitSeriesSchema = z.object({
  position: CountSchema,
  series: z.string(),
  run: z.object({ id: UuidSchema, name: z.string() }),
  data_source_id: UuidSchema,
  job_id: UuidSchema,
  status: IngestionJobStatusSchema,
  destination: UploadDestinationSchema.nullable(),
  failure: z.object({ code: z.string(), message: z.string() }).nullable(),
});

export const SourceFileSplitSchema = z.object({
  id: UuidSchema,
  uploaded_file_id: UuidSchema.nullable(),
  filename: z.string().nullable(),
  active: CountSchema,
  series: z.array(SplitSeriesSchema),
  failures: z.array(
    z.object({ code: z.string(), count: CountSchema, series: z.array(z.string()) })
  ),
});

export const SplitRowsRefusalSchema = z.object({
  code: z.literal('source_file_split_invalid'),
  errors: z.array(z.object({ pointer: z.string(), code: z.string(), series: z.string() })),
  error_total: CountSchema,
});

export type SplitRowBody = z.infer<typeof SplitRowBodySchema>;
export type SourceFileSplitBody = z.infer<typeof SourceFileSplitBodySchema>;
export type SourceFileSplitReceipt = z.infer<typeof SourceFileSplitReceiptSchema>;
export type SourceFileSplit = z.infer<typeof SourceFileSplitSchema>;
