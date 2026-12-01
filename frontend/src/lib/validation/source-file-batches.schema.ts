import { z } from 'zod';
import { CountSchema, UuidSchema } from './common.schema';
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

export const BatchRowsRefusalSchema = z.object({
  code: z.literal('source_file_batch_invalid'),
  errors: z.array(z.object({ pointer: z.string(), code: z.string(), source_file_id: UuidSchema })),
  error_total: CountSchema,
});

export type BatchRowBody = z.infer<typeof BatchRowBodySchema>;
export type SourceFileBatchBody = z.infer<typeof SourceFileBatchBodySchema>;
