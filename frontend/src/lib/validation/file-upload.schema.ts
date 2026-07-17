import { z } from 'zod';
import { DatetimeSchema, UuidSchema } from './common.schema';

const MAX_FILE_SIZE = 50 * 1024 * 1024; // 50MB

// Ingestion path selector: continuous time-series CSV vs one-row-per-analyte assay CSV.
export const FileKindSchema = z.enum(['timeseries', 'assay']);

export const AllowedFileTypesSchema = z.enum([
  'text/csv',
  'application/vnd.ms-excel',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/json',
  'text/plain',
  'application/pdf',
]);

export const FileUploadSchema = z.object({
  name: z.string().min(1).max(255),
  size: z.number().positive().max(MAX_FILE_SIZE),
  type: AllowedFileTypesSchema,
  lastModified: z.number(),
});

export const UploadResponseSchema = z.object({
  success: z.boolean(),
  fileId: UuidSchema.optional(),
  fileName: z.string(),
  message: z.string().optional(),
  errors: z.array(z.string()).optional(),
});

export const FileProcessingStatusSchema = z.enum(['pending', 'processing', 'completed', 'failed']);

export const ProcessedFileSchema = z.object({
  id: UuidSchema,
  originalName: z.string(),
  uploadedAt: DatetimeSchema,
  processedAt: DatetimeSchema.optional(),
  status: FileProcessingStatusSchema,
  size: z.number(),
  type: AllowedFileTypesSchema,
  extractedData: z.record(z.unknown()).optional(),
  errors: z.array(z.string()).optional(),
});

export type FileKind = z.infer<typeof FileKindSchema>;
export type FileUpload = z.infer<typeof FileUploadSchema>;
export type UploadResponse = z.infer<typeof UploadResponseSchema>;
export type ProcessedFile = z.infer<typeof ProcessedFileSchema>;
export type FileProcessingStatus = z.infer<typeof FileProcessingStatusSchema>;

// Resolution status schemas (match backend)
export const AmbiguousResolutionSchema = z.object({
  selected: z.string(),
  candidates: z.array(z.string()),
});

export const ResolutionStatusSchema = z.object({
  resolved: z.array(z.string()),
  auto_created: z.array(z.string()),
  ambiguous: z.record(z.string(), AmbiguousResolutionSchema),
  fallback: z.array(z.string()),
  unresolved: z.array(z.string()).default([]),
});

// Full file upload response from backend (CSV processing)
export const FileUploadResponseSchema = z.object({
  file_id: z.string(),
  run_id: z.string(),
  filename: z.string(),
  status: z.string(),
  rows_processed: z.number().int().nonnegative(),
  columns_detected: z.array(z.string()),
  time_ranges: z.record(z.string(), z.tuple([z.number(), z.number()])),
  resolution_status: ResolutionStatusSchema.optional(),
  skipped_measurements: z.array(z.string()).optional(),
  warnings: z.array(z.string()).optional(),
});

export type FileUploadResponse = z.infer<typeof FileUploadResponseSchema>;
export type ResolutionStatus = z.infer<typeof ResolutionStatusSchema>;
export type AmbiguousResolution = z.infer<typeof AmbiguousResolutionSchema>;
