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
