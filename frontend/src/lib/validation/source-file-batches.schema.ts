import { z } from 'zod';
import { CountSchema, DatetimeSchema, UuidSchema } from './common.schema';
import { UploadDestinationSchema } from './upload-destination.schema';

/** One staged file, the zone of its naive times, and at most one place it is read into. */
const BatchRowBodySchema = z
  .object({
    source_file_id: UuidSchema,
    timezone: z.string().nullable(),
    run_id: UuidSchema.optional(),
    destination: UploadDestinationSchema.optional(),
    new_run_name: z.string().optional(),
  })
  .strict();

export const SourceFileBatchBodySchema = z.object({
  source_profile_revision_id: UuidSchema,
  rows: z.array(BatchRowBodySchema),
  experiment_etags: z.record(UuidSchema, z.string()),
});

export const StagedSourceFilePageSchema = z.object({
  items: z.array(
    z.object({
      id: UuidSchema,
      original_name: z.string(),
      duplicate: z.enum(['staged', 'ingested']).nullable(),
    })
  ),
  next_cursor: z.string().nullable(),
});

export const StagedSourceFileCountSchema = z.object({ count: CountSchema });

export const SourceFileBatchReceiptSchema = z.object({
  receipt_id: UuidSchema,
  operation: z.literal('source_files.batch'),
  idempotency_key: z.string().min(1),
  status_code: z.number().int(),
  committed_at: DatetimeSchema,
  result: z.object({ kind: z.literal('source_file_batch'), id: UuidSchema }).strict(),
});

const BatchFileSchema = z.object({
  position: CountSchema,
  source_file_id: UuidSchema,
  filename: z.string(),
  status: z.enum(['pending', 'ingesting', 'ingested', 'failed', 'skipped']),
  run: z.object({ id: UuidSchema, name: z.string() }).nullable(),
  reason: z
    .object({
      code: z.string(),
      message: z.string().nullable(),
      row: z.number().int().nullable(),
      column: z.string().nullable(),
      cell: z.string().nullable(),
    })
    .nullable(),
});

export const SourceFileBatchSchema = z.object({
  id: UuidSchema,
  pending: CountSchema,
  ingesting: CountSchema,
  ingested: CountSchema,
  failed: CountSchema,
  skipped: CountSchema,
  reasons: z.array(
    z.object({ status: z.enum(['failed', 'skipped']), code: z.string(), count: CountSchema })
  ),
  files: z.array(BatchFileSchema),
});

export const BatchRowsRefusalSchema = z.object({
  code: z.literal('source_file_batch_invalid'),
  errors: z.array(z.object({ pointer: z.string(), code: z.string(), source_file_id: UuidSchema })),
  error_total: CountSchema,
});

export type BatchRowBody = z.infer<typeof BatchRowBodySchema>;
export type SourceFileBatchBody = z.infer<typeof SourceFileBatchBodySchema>;
export type StagedSourceFilePage = z.infer<typeof StagedSourceFilePageSchema>;
export type StagedSourceFile = StagedSourceFilePage['items'][number];
export type StagedSourceFileCount = z.infer<typeof StagedSourceFileCountSchema>;
export type SourceFileBatchReceipt = z.infer<typeof SourceFileBatchReceiptSchema>;
export type SourceFileBatch = z.infer<typeof SourceFileBatchSchema>;
export type BatchFile = z.infer<typeof BatchFileSchema>;
export type BatchReason = SourceFileBatch['reasons'][number];
