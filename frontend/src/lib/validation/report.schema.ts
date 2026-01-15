import { z } from 'zod';
import { BatchIdSchema } from './common.schema';

export const ReportTypeSchema = z.enum([
  'batch-summary',
  'quality-analysis',
  'productivity',
  'compliance',
  'deviation',
  'custom',
]);

export const ReportStatusSchema = z.enum(['draft', 'review', 'approved', 'published', 'archived']);

export const ReportSectionSchema = z.object({
  id: z.string(),
  title: z.string(),
  content: z.string(),
  order: z.number(),
  type: z.enum(['text', 'chart', 'table', 'image']),
  data: z.record(z.unknown()).optional(),
});

export const ReportTemplateSchema = z.object({
  id: z.string().uuid(),
  name: z.string(),
  type: ReportTypeSchema,
  sections: z.array(ReportSectionSchema),
  defaultParameters: z.record(z.unknown()).optional(),
});

export const ReportSchema = z.object({
  id: z.string().uuid(),
  title: z.string().min(1).max(200),
  type: ReportTypeSchema,
  status: ReportStatusSchema,
  batchIds: z.array(BatchIdSchema).optional(),
  dateRange: z
    .object({
      start: z.string().datetime(),
      end: z.string().datetime(),
    })
    .optional(),
  sections: z.array(ReportSectionSchema),
  author: z.object({
    id: z.string().uuid(),
    name: z.string(),
  }),
  reviewers: z
    .array(
      z.object({
        id: z.string().uuid(),
        name: z.string(),
        reviewedAt: z.string().datetime().optional(),
        status: z.enum(['pending', 'approved', 'rejected']),
        comments: z.string().optional(),
      })
    )
    .optional(),
  templateId: z.string().uuid().optional(),
  generatedAt: z.string().datetime(),
  publishedAt: z.string().datetime().optional(),
  metadata: z.record(z.unknown()).optional(),
});

export const ReportExportFormatSchema = z.enum(['pdf', 'docx', 'xlsx', 'html', 'json']);

export const ReportExportOptionsSchema = z.object({
  format: ReportExportFormatSchema,
  includeRawData: z.boolean().optional(),
  includeCharts: z.boolean().optional(),
  includeMetadata: z.boolean().optional(),
  watermark: z.boolean().optional(),
});

export type Report = z.infer<typeof ReportSchema>;
export type ReportType = z.infer<typeof ReportTypeSchema>;
export type ReportStatus = z.infer<typeof ReportStatusSchema>;
export type ReportSection = z.infer<typeof ReportSectionSchema>;
export type ReportTemplate = z.infer<typeof ReportTemplateSchema>;
export type ReportExportFormat = z.infer<typeof ReportExportFormatSchema>;
export type ReportExportOptions = z.infer<typeof ReportExportOptionsSchema>;
