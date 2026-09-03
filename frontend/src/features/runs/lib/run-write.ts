import { isAPIError } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';

export const RENAME_DENIED = 'Renaming a run needs the scientist role in this workspace.';
export const ARCHIVE_DENIED = 'Archiving a run needs the admin role in this workspace.';
export const RESTORE_DENIED = 'Restoring a run needs the scientist role in this workspace.';

// The 403 from `require_workspace_role` carries a dict detail no generic extractor renders.
// A 5xx is caught first: `attemptRequest` reads a non-JSON error body as text, so a
// gateway's HTML page would be shown in full.
export function runWriteErrorMessage(error: unknown, permissionDenied: string): string {
  if (isAPIError(error)) {
    if (error.status === 403) return permissionDenied;
    if (error.status >= 500) return 'The server could not complete that. Try again shortly.';
  }
  return getApiErrorMessage(error);
}
