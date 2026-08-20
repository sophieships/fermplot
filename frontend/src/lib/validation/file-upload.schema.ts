import { z } from 'zod';

// Ingestion path selector: continuous time-series CSV vs one-row-per-analyte assay CSV.
export const FileKindSchema = z.enum(['timeseries', 'assay']);

export type FileKind = z.infer<typeof FileKindSchema>;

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
