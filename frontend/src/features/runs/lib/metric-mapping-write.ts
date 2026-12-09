import type { CommandRefusal } from '@/hooks/use-receipt-command';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode, SHARED_REFUSALS } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';

export const MAPPING_REVIEW_DENIED =
  'Reviewing metric mappings needs the technician role in this workspace.';

const MAPPING_REFUSALS: Readonly<Record<string, string>> = {
  ...SHARED_REFUSALS,
  metric_not_found: 'This metric is not in the active catalog. Choose another metric.',
  unit_not_found: 'This unit is not in the unit catalog. Choose another unit.',
  mapping_unresolved: 'Assign a metric to this column before confirming it.',
  workspace_permission_denied: MAPPING_REVIEW_DENIED,
};

export function mappingWriteError(error: unknown): string {
  const code = isAPIError(error) ? problemCode(error.body) : null;
  return (code && MAPPING_REFUSALS[code]) || getApiErrorMessage(error);
}

export function mappingRefusal(failure: unknown): CommandRefusal | null {
  if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure) };
  if (!isAPIError(failure) || failure.status >= 500) return null;
  return { error: mappingWriteError(failure) };
}
