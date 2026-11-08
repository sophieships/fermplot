import { z } from 'zod';
import { ArtifactAttributionSchema } from './artifacts.schema';
import { DatetimeSchema, UuidSchema } from './common.schema';
import { RevisionSchema } from './experiments.schema';
import { DigestSchema } from './prepared-study.schema';

export const ReportExportCreateSchema = z
  .object({
    format: z.enum(['html', 'pdf']),
    renderer_profile: z.literal('publication-v1'),
  })
  .strict();

const ReportExportStateSchema = z.enum(['queued', 'running', 'succeeded', 'failed']);
export const OpenReportExportStateSchema = ReportExportStateSchema.extract(['queued', 'running']);
export const TerminalReportExportStateSchema = ReportExportStateSchema.extract([
  'succeeded',
  'failed',
]);

export const ReportExportReadSchema = z
  .object({
    schema_version: z.literal(1),
    id: UuidSchema,
    publication_id: UuidSchema,
    format: z.enum(['html', 'pdf']),
    renderer_profile: z.literal('publication-v1'),
    manifest_hash: DigestSchema,
    state: ReportExportStateSchema,
    failure_code: z.string().nullable(),
    attempt_count: z.number().int().min(0).max(3),
    control_revision: z.number().int().positive(),
    requester: ArtifactAttributionSchema,
    output: z
      .object({
        file_id: UuidSchema,
        media_type: z.string(),
        byte_length: z.number().int().positive(),
        sha256: DigestSchema,
        filename: z.string(),
        renderer_build: DigestSchema,
        digests: z.record(z.string(), z.string()),
        created_at: DatetimeSchema,
      })
      .strict()
      .nullable(),
    created_at: DatetimeSchema,
    finished_at: DatetimeSchema.nullable(),
  })
  .strict();

export const ReportExportPageSchema = z
  .object({
    schema_version: z.literal(1),
    items: z.array(ReportExportReadSchema),
    next_cursor: z.string().nullable(),
  })
  .strict();

export const ReportExportReceiptSchema = z
  .object({
    receipt_id: UuidSchema,
    operation: z.string(),
    idempotency_key: z.string(),
    status_code: z.number().int(),
    committed_at: DatetimeSchema,
    result: z
      .object({
        kind: z.literal('report_export'),
        id: UuidSchema,
        record_revision: RevisionSchema,
      })
      .strict(),
  })
  .strict();

export type ReportExportCreate = z.infer<typeof ReportExportCreateSchema>;
export type ReportExportState = z.infer<typeof ReportExportStateSchema>;
export type ReportExportRead = z.infer<typeof ReportExportReadSchema>;
export type ReportExportPage = z.infer<typeof ReportExportPageSchema>;
export type ReportExportReceipt = z.infer<typeof ReportExportReceiptSchema>;
