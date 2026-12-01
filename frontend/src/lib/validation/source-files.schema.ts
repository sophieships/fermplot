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

const PreviewReadingOffset = z.looseObject({ ts_utc: DatetimeSchema.nullable() });
export const PreviewReadChecks = z.looseObject({
  series: z.array(z.looseObject({ first: PreviewReadingOffset, last: PreviewReadingOffset })),
  accounting: z
    .looseObject({
      unread_sample: z
        .array(z.looseObject({ row: z.number() }))
        .refine(
          (sample) =>
            sample.every((line, index) => index === 0 || line.row > sample[index - 1].row),
          {
            message: 'unread_sample rows must be in file order, each once',
          }
        ),
    })
    .nullable(),
});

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
