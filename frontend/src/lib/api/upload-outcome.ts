import type { components } from './generated/openapi';

type Schemas = components['schemas'];

export type FileUploadOutcome =
  | Schemas['FileUploadResponse']
  | Schemas['FileUploadAcceptedResponse'];

export function isCompletedPlainUpload(
  outcome: FileUploadOutcome
): outcome is Schemas['FileUploadResponse'] {
  // A replay can report a terminal job status. The duplicate-file result has no job reference.
  return (
    outcome.status === 'processing' ||
    ((outcome.status === 'completed' || outcome.status === 'failed') && outcome.job_id === null)
  );
}
