import type { CommandRefusal } from '@/hooks/use-receipt-command';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode, SHARED_REFUSALS } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';

const MAPPING_REFUSALS: Readonly<Record<string, string>> = {
  ...SHARED_REFUSALS,
  metric_not_found: 'This metric is not in the active catalogue. Choose another metric.',
  unit_not_found: 'This unit is not in the unit catalogue. Choose another unit.',
  mapping_unresolved: 'Assign a metric to this column before confirming it.',
  workspace_permission_denied:
    'Reviewing metric mappings needs the technician role in this workspace.',
};

const UNITLESS_REFUSALS: Readonly<Record<string, string>> = {
  ...SHARED_REFUSALS,
  scientific_catalogue_required:
    'An active reviewed scientific catalogue is required before observations can be confirmed as unitless.',
  metric_not_unitless: 'This metric is not approved as unitless in the scientific catalogue.',
  unitless_review_empty: 'No observations with missing units remain for this metric.',
  unitless_evidence_unsupported:
    'The retained source evidence does not support a unitless confirmation.',
  unitless_review_changed: 'The data or catalogue changed. Review the current observations again.',
  workspace_permission_denied:
    'Confirming observations as unitless needs the admin role in this workspace.',
};

function refusalText(messages: Readonly<Record<string, string>>) {
  return (error: unknown): string => {
    const code = isAPIError(error) ? problemCode(error.body) : null;
    return (code && messages[code]) || getApiErrorMessage(error);
  };
}

export const mappingWriteError = refusalText(MAPPING_REFUSALS);
export const unitlessReviewError = refusalText(UNITLESS_REFUSALS);

export function mappingRefusal(failure: unknown): CommandRefusal | null {
  if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure) };
  if (!isAPIError(failure) || failure.status >= 500) return null;
  return { error: mappingWriteError(failure) };
}
