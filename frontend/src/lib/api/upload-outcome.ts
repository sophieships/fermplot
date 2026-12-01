import { IngestionJobStatusSchema } from '@/lib/validation/ingestion-status.schema';
import type { components } from './generated/openapi';

type Schemas = components['schemas'];

export type FileUploadOutcome =
  | Schemas['FileUploadResponse']
  | Schemas['FileUploadAcceptedResponse'];

type PlainUploadResult =
  | { kind: 'file'; response: Schemas['FileUploadResponse'] }
  | { kind: 'job'; receipt: Schemas['FileUploadAcceptedResponse'] }
  | { kind: 'unavailable' };

function isCompletedPlainUpload(
  outcome: FileUploadOutcome
): outcome is Schemas['FileUploadResponse'] {
  // A replay can report a terminal job status. The duplicate-file result has no job reference.
  return (
    outcome.status === 'processing' ||
    ((outcome.status === 'completed' || outcome.status === 'failed') && outcome.job_id === null)
  );
}

export function classifyPlainUpload(outcome: FileUploadOutcome): PlainUploadResult {
  if (isCompletedPlainUpload(outcome)) return { kind: 'file', response: outcome };
  if (
    IngestionJobStatusSchema.safeParse(outcome.status).success &&
    typeof outcome.job_id === 'string' &&
    outcome.job_id.length > 0
  ) {
    return { kind: 'job', receipt: outcome };
  }
  return { kind: 'unavailable' };
}
