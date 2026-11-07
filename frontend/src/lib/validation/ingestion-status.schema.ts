import { z } from 'zod';

export const IngestionJobStatusSchema = z.enum([
  'pending',
  'running',
  'completed',
  'failed',
  'superseded',
  'dead_letter',
]);

export const OpenIngestionJobStatusSchema = IngestionJobStatusSchema.extract(['pending', 'running']);

export const TerminalIngestionJobStatusSchema = IngestionJobStatusSchema.exclude(
  OpenIngestionJobStatusSchema.options
);

export const UploadedFileStatusSchema = z.enum(['processing', 'completed', 'failed']);

export type IngestionJobStatus = z.infer<typeof IngestionJobStatusSchema>;
