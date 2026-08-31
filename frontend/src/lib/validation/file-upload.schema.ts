import { z } from 'zod';
import { DataRevisionSchema } from './common.schema';

// Ingestion path selector: continuous time-series CSV vs one-row-per-analyte assay CSV.
export const FileKindSchema = z.enum(['timeseries', 'assay']);

export type FileKind = z.infer<typeof FileKindSchema>;

export const SourceInterpretationSchema = z.object({
  kind: FileKindSchema,
  timezone: z.string().nullable(),
  timestamp_policy: z.string(),
  parser_version: z.string(),
  fingerprint: z.string().length(64),
});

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
// truth. Its `Optional[...]` fields serialize as an explicit `null` — the route sets no
// `response_model_exclude_none` — so `file_id`, `job_id` and `resolution_status` each have
// to accept one. The duplicate short-circuit answers 200 with `file_id: null` whenever the
// deduped data source has no uploaded file behind it. `time_ranges` is
// `dict[str, list[float]]`, not a fixed pair. Narrowing any of these rejects a response the
// server considers a success (#490).
export const FileUploadResponseSchema = z.object({
  file_id: z.string().nullable().optional(),
  data_source_id: z.string(),
  run_id: z.string(),
  data_revision: DataRevisionSchema,
  filename: z.string(),
  status: z.string(),
  rows_processed: z.number().int().nonnegative(),
  columns_detected: z.array(z.string()),
  time_ranges: z.record(z.string(), z.array(z.number())),
  resolution_status: ResolutionStatusSchema.nullable().optional(),
  skipped_measurements: z.array(z.string()).optional(),
  warnings: z.array(z.string()).optional(),
  job_id: z.string().nullable().optional(),
  is_duplicate: z.boolean().default(false),
  interpretation: SourceInterpretationSchema,
});

export const FileUploadAcceptedResponseSchema = z.object({
  file_id: z.string().nullable().optional(),
  data_source_id: z.string(),
  run_id: z.string(),
  filename: z.string(),
  status: z.string(),
  job_id: z.string(),
  is_duplicate: z.boolean().default(false),
  interpretation: SourceInterpretationSchema,
});

export const FileUploadOutcomeSchema = z.union([
  FileUploadResponseSchema,
  FileUploadAcceptedResponseSchema,
]);

export type FileUploadResponse = z.infer<typeof FileUploadResponseSchema>;
export type FileUploadAcceptedResponse = z.infer<typeof FileUploadAcceptedResponseSchema>;
export type FileUploadOutcome = z.infer<typeof FileUploadOutcomeSchema>;
export type SourceInterpretation = z.infer<typeof SourceInterpretationSchema>;
export type ResolutionStatus = z.infer<typeof ResolutionStatusSchema>;
export type AmbiguousResolution = z.infer<typeof AmbiguousResolutionSchema>;
