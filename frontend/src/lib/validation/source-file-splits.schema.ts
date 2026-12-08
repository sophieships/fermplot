import { z } from 'zod';
import { CountSchema, UuidSchema } from './common.schema';
import { LayoutFieldsSchema } from './source-files.schema';
import { UploadDestinationSchema } from './upload-destination.schema';

/** One series and exactly one place it is read into. */
const SplitRowBodySchema = z.union([
  z.object({ series: z.string(), run_id: UuidSchema }).strict(),
  z.object({ series: z.string(), destination: UploadDestinationSchema }).strict(),
  z.object({ series: z.string(), new_run_name: z.string() }).strict(),
]);

export const SourceFileSplitBodySchema = z.object({
  layout_profile: LayoutFieldsSchema,
  timezone: z.string().nullable(),
  rows: z.array(SplitRowBodySchema),
  experiment_etags: z.record(UuidSchema, z.string()),
});

export const SplitRowsRefusalSchema = z.object({
  code: z.literal('source_file_split_invalid'),
  errors: z.array(z.object({ pointer: z.string(), code: z.string(), series: z.string() })),
  error_total: CountSchema,
});

export const SplitDuplicateRefusalSchema = z.object({
  code: z.literal('source_file_duplicate'),
  ingested_source: z.object({ id: UuidSchema, name: z.string(), run_id: UuidSchema }),
});

export type SplitRowBody = z.infer<typeof SplitRowBodySchema>;
export type SourceFileSplitBody = z.infer<typeof SourceFileSplitBodySchema>;
