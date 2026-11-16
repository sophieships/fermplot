import { z } from 'zod';
import { CountSchema, DatetimeSchema, JsonValueSchema, UuidSchema } from './common.schema';

const RowSchema = z.number().int().positive();
const FieldsSchema = z.record(z.string(), JsonValueSchema);

export const StagedSourceFileReceiptSchema = z.object({
  receipt_id: UuidSchema,
  operation: z.literal('source_files.stage'),
  idempotency_key: z.string().min(1),
  status_code: z.number().int(),
  committed_at: DatetimeSchema,
  result: z.object({ kind: z.literal('staged_source_file'), id: UuidSchema }).strict(),
});

const CellSchema = z.object({ row: RowSchema, column: CountSchema, text: z.string() });

const QuestionSchema = z.object({
  id: z.string().min(1),
  kind: z.enum([
    'decimal',
    'time_encoding',
    'date_order',
    'elapsed_unit',
    'time_column',
    'identifier',
    'series',
    'shape',
  ]),
  columns: z.array(CountSchema),
  options: z.array(
    z.object({
      id: z.string().min(1),
      label: z.string(),
      sets: FieldsSchema,
      explains: CountSchema.nullable(),
    })
  ),
  evidence: z.array(CellSchema),
  per_column: z.boolean(),
});

const ProposalSchema = z.object({
  fields: FieldsSchema,
  questions: z.array(QuestionSchema),
});

const RefusalSchema = z.object({
  code: z.string().min(1),
  message: z.string(),
  context: FieldsSchema,
});

export const SourceFileInspectionSchema = z.object({
  schema_version: z.literal(1),
  sample: z.array(z.object({ row: RowSchema, cells: z.array(z.string()) })),
  proposal: ProposalSchema.nullable(),
  refusal: RefusalSchema.nullable(),
});

const ReadingSchema = z.object({
  row: RowSchema,
  time_hours: z.number(),
  ts_utc: DatetimeSchema.nullable(),
  value_raw: z.string(),
});

const SeriesSchema = z.object({
  channel: z.string(),
  column_position: CountSchema,
  unit_symbol: z.string().nullable(),
  record_count: CountSchema,
  first: ReadingSchema,
  last: ReadingSchema,
  binding: z
    .object({
      metric: z.object({ id: UuidSchema, code: z.string(), name: z.string() }).nullable(),
      unit: z.object({ id: UuidSchema, symbol: z.string() }).nullable(),
    })
    .nullable(),
  withheld: z.string().min(1).nullable(),
});

export const SourceFilePreviewSchema = z.object({
  schema_version: z.literal(1),
  series: z.array(SeriesSchema),
  accounting: z
    .object({ rows_read: CountSchema, rows_excluded: CountSchema, blank_rows: CountSchema })
    .nullable(),
  refusal: RefusalSchema.nullable(),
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

export type LayoutFields = z.infer<typeof FieldsSchema>;
export type LayoutQuestion = z.infer<typeof QuestionSchema>;
export type LayoutProposal = z.infer<typeof ProposalSchema>;
export type SourceFileRefusal = z.infer<typeof RefusalSchema>;
export type StagedSourceFileReceipt = z.infer<typeof StagedSourceFileReceiptSchema>;
export type SourceFileInspection = z.infer<typeof SourceFileInspectionSchema>;
export type SourceFilePreview = z.infer<typeof SourceFilePreviewSchema>;
export type PreviewSeries = z.infer<typeof SeriesSchema>;
