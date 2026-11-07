import { useQuery } from '@tanstack/react-query';
import { accessRequestsAPI } from '@/lib/api/endpoints/access-requests';
import type { AccessRequestStatus } from '@/lib/validation/access-request.schema';

export const accessRequestKeys = {
  all: () => ['access-requests'] as const,
  list: (status: AccessRequestStatus) => ['access-requests', status] as const,
};

// The admin page shares this query key, so an approve or decline there updates the badge through invalidation.
const PENDING_COUNT_REFRESH_MS = 60_000;

/** Pending sign-up count for the sidebar badge; `null` until known (and when disabled), so "not known" is not shown as 0. */
export function usePendingAccessRequestCount({ enabled = true } = {}): number | null {
  const { data } = useQuery({
    queryKey: accessRequestKeys.list('pending'),
    queryFn: () => accessRequestsAPI.list('pending'),
    enabled,
    // The badge's own staleTime, matched to the poll: under the app-wide 5-minute default every
    // sidebar remount re-asked. staleTime is per observer, so the admin page's is unaffected.
    staleTime: PENDING_COUNT_REFRESH_MS,
    refetchInterval: enabled ? PENDING_COUNT_REFRESH_MS : false,
    refetchIntervalInBackground: false,
  });
  return data?.total ?? null;
}
