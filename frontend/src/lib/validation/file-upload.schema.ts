import { z } from 'zod';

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
  size: z
    .number()
    .positive()
    .max(50 * 1024 * 1024), // Max 50MB
  type: AllowedFileTypesSchema,
  lastModified: z.number(),
});

export const UploadResponseSchema = z.object({
  success: z.boolean(),
  fileId: z.string().uuid().optional(),
  fileName: z.string(),
  message: z.string().optional(),
  errors: z.array(z.string()).optional(),
});

export const FileProcessingStatusSchema = z.enum(['pending', 'processing', 'completed', 'failed']);

export const ProcessedFileSchema = z.object({
  id: z.string().uuid(),
  originalName: z.string(),
  uploadedAt: z.string().datetime(),
  processedAt: z.string().datetime().optional(),
  status: FileProcessingStatusSchema,
  size: z.number(),
  type: AllowedFileTypesSchema,
  extractedData: z.record(z.unknown()).optional(),
  errors: z.array(z.string()).optional(),
});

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
});

// Full file upload response from backend (CSV processing)
export const FileUploadResponseSchema = z.object({
  file_id: z.string(),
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
