import { isAPIError } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';

/**
 * The sentences a denied run write gets.
 *
 * One copy, because the same rule denies the same action from two surfaces — the run-detail
 * menu and the runs-list toolbar — and two copies of a user-facing sentence drift.
 */
export const RENAME_DENIED = 'Renaming a run needs the scientist role in this workspace.';
export const ARCHIVE_DENIED = 'Archiving a run needs the admin role in this workspace.';
export const RESTORE_DENIED = 'Restoring a run needs the scientist role in this workspace.';

/**
 * The sentence a failed run write gets.
 *
 * A 403 on these routes has one source, `require_workspace_role`
 * (`backend/app/core/authorization.py:70-76`), whose detail is the dict
 * `{"code": "workspace_permission_denied"}` — not a sentence any generic extractor can
 * render. A 5xx is caught before the generic path too: `attemptRequest` reads a non-JSON
 * error body as text, so a gateway's HTML page would otherwise be shown to the user in
 * full. Everything else the shared helper already handles.
 */
export function runWriteErrorMessage(error: unknown, permissionDenied: string): string {
  if (isAPIError(error)) {
    if (error.status === 403) return permissionDenied;
    if (error.status >= 500) return 'The server could not complete that. Try again shortly.';
  }
  return getApiErrorMessage(error);
}
