import { z } from 'zod';
import { CountSchema, DatetimeSchema, JsonValueSchema, UuidSchema } from './common.schema';

export const StagedSourceFileReceiptSchema = z.object({
  receipt_id: UuidSchema,
  operation: z.literal('source_files.stage'),
  idempotency_key: z.string().min(1),
  status_code: z.number().int(),
  committed_at: DatetimeSchema,
  result: z.object({ kind: z.literal('staged_source_file'), id: UuidSchema }),
});

export const LayoutFieldsSchema = z.record(z.string(), JsonValueSchema);

export const PreviewBoundRefusalSchema = z.object({
  detail: z.object({
    code: z.literal('preview_bound_exceeded'),
    message: z.string(),
    bound: z.string(),
    limit: CountSchema,
    found: CountSchema,
  }),
});

export const InspectionChoiceRefusalSchema = z.object({
  detail: z
    .object({
      code: z.enum(['layout_sheet_not_found', 'layout_header_row_out_of_range']),
      message: z.string(),
    })
    .catchall(JsonValueSchema),
});

export type LayoutFields = z.infer<typeof LayoutFieldsSchema>;
