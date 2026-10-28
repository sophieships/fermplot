import { z } from 'zod';
import { commandSignature } from '@/hooks/use-command-replay';
import {
  isAccessRefusal,
  isAPIError,
  isNetworkError,
  isTimeoutError,
  isValidationError,
} from '@/lib/api/errors';
import { problemDetail, SHARED_REFUSALS } from '@/lib/api/problem';
import type { PlannedUnit } from '@/lib/validation/experiment-design.schema';
import type { ExperimentDetail } from '@/lib/validation/experiments.schema';
import type { FileKind } from '@/lib/validation/file-upload.schema';
import type { UploadDestination } from '@/lib/validation/upload-destination.schema';

export const UPLOADABLE_EXPERIMENT_STATUSES: ReadonlySet<string> = new Set(['planned', 'active']);

export function experimentAcceptsUploads(status: string): boolean {
  return UPLOADABLE_EXPERIMENT_STATUSES.has(status);
}

export type UnitEligibility = 'eligible' | 'has_execution' | 'retired';

export function unitEligibility(
  unit: Pick<PlannedUnit, 'current_run_id' | 'retired_at'>
): UnitEligibility {
  if (unit.retired_at) return 'retired';
  if (unit.current_run_id) return 'has_execution';
  return 'eligible';
}

export interface UploadDestinationContext {
  experiment: ExperimentDetail;
  unit: PlannedUnit;
  etag: string;
}

/**
 * Every part of the server's request fingerprint. A key belongs to exactly one of these; the
 * retained `file` is the immutable object that was sent, never a metadata lookalike.
 */
export interface DestinationUploadRequest {
  file: File;
  fileKind: FileKind;
  timezone: string;
  destination: UploadDestination;
  etag: string;
  key: string;
}

const fileIdentities = new WeakMap<File, number>();
let nextFileIdentity = 0;

// Object identity only: name, size and lastModified can agree across different bytes, and a
// replay under the same key must send the same bytes.
export function fileIdentity(file: File): number {
  const known = fileIdentities.get(file);
  if (known !== undefined) return known;
  fileIdentities.set(file, nextFileIdentity);
  return nextFileIdentity++;
}

export function destinationSignature(request: Omit<DestinationUploadRequest, 'key'>): string {
  const { file, fileKind, timezone, destination, etag } = request;
  return commandSignature('uploadToDestination', [
    fileIdentity(file),
    fileKind,
    timezone,
    destination.experiment_id,
    destination.unit_id,
    etag,
  ]);
}

// Never `run_id` or `force_reprocess`: a destination upload is a new run by contract, and the
// server answers 422 for the combination.
export function destinationFormData(request: DestinationUploadRequest): FormData {
  const formData = new FormData();
  formData.append('file', request.file);
  formData.append('timezone', request.timezone);
  formData.append('file_kind', request.fileKind);
  formData.append('destination', JSON.stringify(request.destination));
  return formData;
}

const FailureDetailSchema = z.object({
  code: z.string(),
  etag: z.string().optional(),
});

export type DestinationUploadFailure =
  | { kind: 'precondition' }
  | { kind: 'denied' }
  | { kind: 'busy' }
  | { kind: 'rejected'; message: string }
  | { kind: 'uncertain'; reason: 'network' | 'response' };

export const REJECTION_MESSAGES: Readonly<Record<string, string>> = {
  ...SHARED_REFUSALS,
  unit_bound: 'This planned unit already has an execution. Choose an empty unit.',
  unit_retired: 'This planned unit has been retired. Choose an active unit.',
  experiment_not_editable: 'This experiment is completed or archived and no longer takes uploads.',
  experiment_legacy_unclassified:
    'An administrator must classify this legacy experiment before it can take uploads.',
  experiment_capacity_exceeded: 'This experiment already holds as many runs as it can take.',
  upload_destination_requires_new_run:
    'A planned-unit upload always creates a new run; it cannot target an existing run.',
  invalid_upload_destination: 'The chosen destination could not be sent. Choose it again.',
  retained_capacity_exhausted: 'The server is out of storage for uploads.',
  upload_too_large: 'This file exceeds the upload size limit.',
};

// Only a decoded 4xx is a decision. A 2xx whose body failed validation, a transport failure or
// an unknown throw may sit on top of a committed receipt, so the request and key stay.
export function classifyDestinationUploadFailure(error: unknown): DestinationUploadFailure {
  if (isNetworkError(error) || isTimeoutError(error))
    return { kind: 'uncertain', reason: 'network' };
  if (isValidationError(error) || !isAPIError(error))
    return { kind: 'uncertain', reason: 'response' };
  if (isAccessRefusal(error)) return { kind: 'denied' };
  if (error.status >= 500) return { kind: 'uncertain', reason: 'network' };
  const detail = problemDetail(error.body, FailureDetailSchema);
  const code = detail?.code ?? null;
  if (error.status === 412) return { kind: 'precondition' };
  if (code === 'command_busy') return { kind: 'busy' };
  const message =
    (code && REJECTION_MESSAGES[code]) ??
    (typeof error.body === 'object' &&
    error.body &&
    typeof (error.body as { detail?: unknown }).detail === 'string'
      ? ((error.body as { detail: string }).detail satisfies string)
      : 'The upload was not accepted. Review the file and destination.');
  return { kind: 'rejected', message };
}
