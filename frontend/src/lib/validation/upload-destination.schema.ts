import { z } from 'zod';
import { UuidSchema } from './common.schema';
import { RevisionSchema } from './experiments.schema';

export const UploadDestinationSchema = z
  .object({ experiment_id: UuidSchema, unit_id: UuidSchema })
  .strict();

/** The reference-only 202 for a destination upload: approved parent revisions, not a binding. */
export const UploadDestinationAcceptedSchema = z.object({
  receipt_id: UuidSchema,
  result_kind: z.literal('ingestion_job'),
  job_id: UuidSchema,
  destination: UploadDestinationSchema,
  expected_record_revision: RevisionSchema,
  expected_context_revision: RevisionSchema,
});

export const BoundUploadDestinationSchema = z.object({
  experiment_id: UuidSchema,
  unit_id: UuidSchema,
  binding_id: UuidSchema,
  receipt_id: UuidSchema,
  record_revision: RevisionSchema,
  context_revision: RevisionSchema,
});

export type UploadDestination = z.infer<typeof UploadDestinationSchema>;
export type UploadDestinationAccepted = z.infer<typeof UploadDestinationAcceptedSchema>;
export type BoundUploadDestination = z.infer<typeof BoundUploadDestinationSchema>;
