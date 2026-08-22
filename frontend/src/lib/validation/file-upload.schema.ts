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

// Full file upload response from backend (CSV processing).
// WHY the odd-looking nullability: this mirrors `FileUploadResponse` in
// `backend/app/schemas/bioprocess.py` field by field, and that model is the source of
// truth. `file_id` and `job_id` are `Optional[str]` there — the duplicate short-circuit
// answers 200 with `file_id: null` — and `time_ranges` is `dict[str, list[float]]`, not a
// fixed pair. Narrowing any of these here rejects responses the server considers a success.
export const FileUploadResponseSchema = z.object({
  file_id: z.string().nullable().optional(),
  data_source_id: z.string(),
  run_id: z.string(),
  filename: z.string(),
  status: z.string(),
  rows_processed: z.number().int().nonnegative(),
  columns_detected: z.array(z.string()),
  time_ranges: z.record(z.string(), z.array(z.number())),
  resolution_status: ResolutionStatusSchema.optional(),
  skipped_measurements: z.array(z.string()).optional(),
  warnings: z.array(z.string()).optional(),
  job_id: z.string().nullable().optional(),
  is_duplicate: z.boolean().default(false),
});

export type FileUploadResponse = z.infer<typeof FileUploadResponseSchema>;
export type ResolutionStatus = z.infer<typeof ResolutionStatusSchema>;
export type AmbiguousResolution = z.infer<typeof AmbiguousResolutionSchema>;
