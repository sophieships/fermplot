import { z } from 'zod';
import { CountSchema, DataRevisionSchema } from './common.schema';
import { IngestionJobStatusSchema, UploadedFileStatusSchema } from './ingestion-status.schema';
import { SourceProfileReferenceSchema } from './source-profiles.schema';

const FileKindSchema = z.enum(['timeseries', 'assay']);

export type FileKind = z.infer<typeof FileKindSchema>;

export const FileKindInferenceSchema = z.object({ file_kind: FileKindSchema.nullable() });

export type FileKindInference = z.infer<typeof FileKindInferenceSchema>;

const SourceInterpretationSchema = z.object({
  kind: FileKindSchema,
  timezone: z.string().nullable(),
  timestamp_policy: z.string(),
  parser_version: z.string(),
  options: z.string().nullable().optional(),
  fingerprint: z.string().length(64),
});

const AmbiguousResolutionSchema = z.object({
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

// The server serializes its `Optional` fields as explicit `null`, and `time_ranges` is `dict[str, list[float]]`, not a pair.
// Narrowing either rejects a response the server considers a success (#490).
export const FileUploadResponseSchema = z.object({
  file_id: z.string().nullable().optional(),
  data_source_id: z.string(),
  run_id: z.string(),
  data_revision: DataRevisionSchema,
  filename: z.string(),
  status: UploadedFileStatusSchema,
  rows_processed: CountSchema,
  columns_detected: z.array(z.string()),
  time_ranges: z.record(z.string(), z.array(z.number())),
  resolution_status: ResolutionStatusSchema.nullable().optional(),
  skipped_measurements: z.array(z.string()).optional(),
  warnings: z.array(z.string()).optional(),
  job_id: z.string().nullable().optional(),
  is_duplicate: z.boolean().default(false),
  interpretation: SourceInterpretationSchema,
  source_profile: SourceProfileReferenceSchema.nullable().optional(),
});

const FileUploadAcceptedResponseSchema = z.object({
  file_id: z.string().nullable().optional(),
  data_source_id: z.string(),
  run_id: z.string(),
  filename: z.string(),
  status: IngestionJobStatusSchema,
  job_id: z.string(),
  is_duplicate: z.boolean().default(false),
  interpretation: SourceInterpretationSchema,
  source_profile: SourceProfileReferenceSchema.nullable().optional(),
});

export const FileUploadOutcomeSchema = z.union([
  FileUploadResponseSchema,
  FileUploadAcceptedResponseSchema,
]);

export type FileUploadResponse = z.infer<typeof FileUploadResponseSchema>;
export type FileUploadAcceptedResponse = z.infer<typeof FileUploadAcceptedResponseSchema>;
export type FileUploadOutcome = z.infer<typeof FileUploadOutcomeSchema>;
