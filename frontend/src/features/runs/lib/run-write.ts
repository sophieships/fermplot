import { commandSignature } from '@/hooks/use-command-replay';
import type { CommandRefusal } from '@/hooks/use-receipt-command';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import type { RequiredChangeReason } from '@/lib/change-reason';
import { getApiErrorMessage } from '@/lib/error-utils';

export const RENAME_DENIED = 'Renaming a run needs the scientist role in this workspace.';
export const ORGANISM_DENIED = 'Setting the organism needs the scientist role in this workspace.';
export const VOLUME_DENIED =
  'Declaring the volume source needs the scientist role in this workspace.';
export const GAS_SOURCE_DENIED =
  'Declaring the gas source needs the scientist role in this workspace.';
export const SOLUTIONS_DENIED = 'Editing solutions needs the scientist role in this workspace.';
export const CALIBRATIONS_DENIED =
  'Editing calibrations needs the scientist role in this workspace.';
export const ARCHIVE_DENIED = 'Archiving a run needs the admin role in this workspace.';
export const RESTORE_DENIED = 'Restoring a run needs the scientist role in this workspace.';
export const CURATION_DENIED = 'Curating data quality needs the scientist role in this workspace.';
export const ENTRY_DENIED = 'Entering assay results needs the technician role in this workspace.';
export const ALIGNMENT_DENIED = 'Aligning a clock needs the technician role in this workspace.';

export function runArchiveSignature(
  runId: string,
  changeReason: RequiredChangeReason,
  reason?: string
): string {
  return commandSignature('run.archive', [runId, changeReason, reason ?? null]);
}

// The 403 from `require_workspace_role` carries a dict detail no generic extractor renders.
export function runWriteErrorMessage(error: unknown, permissionDenied: string): string {
  if (isAPIError(error) && error.status === 403) return permissionDenied;
  return getApiErrorMessage(error);
}

export function commandRefusal(permissionDenied: string) {
  return (failure: unknown): CommandRefusal | null => {
    if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure) };
    if (!isAPIError(failure) || failure.status >= 500) return null;
    return {
      error: runWriteErrorMessage(failure, permissionDenied),
      retain: failure.status === 429 || problemCode(failure.body) === 'command_busy',
    };
  };
}
