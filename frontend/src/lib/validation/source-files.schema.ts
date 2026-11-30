import { z } from 'zod';
import { CountSchema, DatetimeSchema, JsonValueSchema, UuidSchema } from './common.schema';
import { IgnoreReasonSchema, SourceProfileMatchSchema } from './source-profiles.schema';

const RowSchema = z.number().int().positive();
const FieldsSchema = z.record(z.string(), JsonValueSchema);

export const StagedSourceFileReceiptSchema = z.object({
  receipt_id: UuidSchema,
  operation: z.literal('source_files.stage'),
  idempotency_key: z.string().min(1),
  status_code: z.number().int(),
  committed_at: DatetimeSchema,
  result: z.object({ kind: z.literal('staged_source_file'), id: UuidSchema }),
});

const RefusalSchema = z.object({
  code: z.string().min(1),
  message: z.string(),
  context: FieldsSchema,
});

const CellSchema = z.object({ row: RowSchema, column: CountSchema, text: z.string() });
const SampleRowSchema = z.object({ row: RowSchema, cells: z.array(z.string()) });

const HeaderRowsSchema = z.union([z.literal(1), z.literal(2)]);

const QuestionSchema = z.object({
  id: z.string().min(1),
  kind: z.enum([
    'table',
    'decimal',
    'time_encoding',
    'date_order',
    'elapsed_unit',
    'time_column',
    'identifier',
    'series',
    'shape',
    'unread_rows',
  ]),
  columns: z.array(CountSchema),
  options: z.array(
    z.object({
      id: z.string().min(1),
      label: z.string(),
      sets: FieldsSchema,
      explains: CountSchema.nullable(),
      table: z.object({ sheet: z.string().nullable(), header_row: RowSchema }).nullable(),
    })
  ),
  evidence: z.array(CellSchema),
  per_column: z.boolean(),
});

const ProposalSchema = z.object({
  fields: FieldsSchema,
  questions: z.array(QuestionSchema),
});

const ContainerSchema = z.discriminatedUnion('kind', [
  z.object({ kind: z.literal('delimited') }),
  z.object({
    kind: z.literal('workbook'),
    sheet: z.string().min(1),
    header_rows: HeaderRowsSchema,
  }),
]);

const TableSchema = z.object({
  header_row: RowSchema,
  header_rows: HeaderRowsSchema,
  units_row: z.boolean(),
  last_row: RowSchema,
  first_column: z.string().min(1),
  last_column: z.string().min(1),
  timed: z.boolean(),
});

const SheetSchema = z.object({
  name: z.string(),
  kind: z.enum(['worksheet', 'chart', 'other']),
  hidden: z.boolean(),
  rows: CountSchema,
  columns: CountSchema,
  unlikely: z.enum(['name', 'text', 'empty', 'unreadable']).nullable(),
  tables: z.array(TableSchema),
  refusal: RefusalSchema.nullable(),
});

const MetricRefSchema = z.object({ id: UuidSchema, code: z.string(), name: z.string() });
const UnitRefSchema = z.object({ id: UuidSchema, symbol: z.string() });

const ChannelCandidatesSchema = z.object({
  channel: z.string(),
  column_position: CountSchema,
  candidates: z.array(
    z.object({
      metric: MetricRefSchema,
      score: z.number(),
      canonical_unit: UnitRefSchema.nullable(),
    })
  ),
});

export const SourceFileInspectionSchema = z.object({
  schema_version: z.literal(1),
  container: ContainerSchema.nullable(),
  header_row: RowSchema.nullable(),
  sheets: z.array(SheetSchema),
  groups: z.array(z.array(z.string())),
  sample: z.array(SampleRowSchema),
  proposal: ProposalSchema.nullable(),
  channels: z.array(ChannelCandidatesSchema),
  refusal: RefusalSchema.nullable(),
  matches: z.array(SourceProfileMatchSchema),
  matches_limited: z.boolean(),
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
    .object({ metric: MetricRefSchema.nullable(), unit: UnitRefSchema.nullable() })
    .nullable(),
  withheld: z.string().min(1).nullable(),
  ignore_reason: IgnoreReasonSchema.nullable(),
});

const DigestSchema = z.string().regex(/^[0-9a-f]{64}$/);

export const SourceFilePreviewSchema = z.object({
  schema_version: z.literal(1),
  preview_digest: DigestSchema,
  series: z.array(SeriesSchema),
  accounting: z
    .object({
      rows_read: CountSchema,
      rows_excluded: CountSchema,
      rows_unread: CountSchema,
      blank_rows: CountSchema,
      unread_row_numbers: z.array(RowSchema),
      unread_sample: z
        .array(SampleRowSchema)
        .refine((lines) => lines.every((line, i) => i === 0 || line.row > lines[i - 1].row), {
          message: 'unread_sample rows must be in file order, each once',
        }),
    })
    .nullable(),
  refusal: RefusalSchema.nullable(),
});

export const SourceFileSeriesSchema = z.object({
  id: UuidSchema,
  sha256: DigestSchema,
  profile_digest: DigestSchema,
  series: z.array(z.object({ label: z.string().min(1), row_count: CountSchema })),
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

export const InspectionChoiceRefusalSchema = z.object({
  detail: z
    .object({
      code: z.enum(['layout_sheet_not_found', 'layout_header_row_out_of_range']),
      message: z.string(),
    })
    .catchall(JsonValueSchema),
});

export type LayoutFields = z.infer<typeof FieldsSchema>;
export type LayoutQuestion = z.infer<typeof QuestionSchema>;
export type LayoutProposal = z.infer<typeof ProposalSchema>;
export type SourceFileRefusal = z.infer<typeof RefusalSchema>;
export type StagedSourceFileReceipt = z.infer<typeof StagedSourceFileReceiptSchema>;
export type SourceFileInspection = z.infer<typeof SourceFileInspectionSchema>;
export type WorkbookSheet = z.infer<typeof SheetSchema>;
export type WorkbookTable = z.infer<typeof TableSchema>;
export type SourceFilePreview = z.infer<typeof SourceFilePreviewSchema>;
export type PreviewSeries = z.infer<typeof SeriesSchema>;
export type ChannelCandidates = z.infer<typeof ChannelCandidatesSchema>;
export type SourceFileSeries = z.infer<typeof SourceFileSeriesSchema>;
