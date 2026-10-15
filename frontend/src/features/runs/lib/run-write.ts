import { isAPIError } from "@/lib/api/errors";
import { getApiErrorMessage } from "@/lib/error-utils";

export const RENAME_DENIED =
  "Renaming a run needs the scientist role in this workspace.";
export const ARCHIVE_DENIED =
  "Archiving a run needs the admin role in this workspace.";
export const RESTORE_DENIED =
  "Restoring a run needs the scientist role in this workspace.";
export const CURATION_DENIED =
  "Curating data quality needs the scientist role in this workspace.";

// The 403 from `require_workspace_role` carries a dict detail no generic extractor renders.
export function runWriteErrorMessage(
  error: unknown,
  permissionDenied: string,
): string {
  if (isAPIError(error) && error.status === 403) return permissionDenied;
  return getApiErrorMessage(error);
}
