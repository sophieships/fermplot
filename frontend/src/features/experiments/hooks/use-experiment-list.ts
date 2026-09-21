'use client';

import { useQuery } from '@tanstack/react-query';
import { isAccessRefusal } from '@/lib/api/errors';
import { experimentKeys } from '@/features/experiments/lib/query-keys';
import { type ExperimentsListParams, experimentsAPI } from '@/lib/api/endpoints/experiments';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

export const EXPERIMENTS_PAGE_SIZE = 50;

export function useExperimentList(params: ExperimentsListParams) {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: experimentKeys.list(scopeKey, params),
    queryFn: ({ signal }) => experimentsAPI.list(params, { signal }),
    // The previous page stays up while the next one loads; a scope switch remounts the
    // shell, so this never bridges two workspaces.
    placeholderData: (previousData, previousQuery) =>
      isAccessRefusal(previousQuery?.state.error) ? undefined : previousData,
    retry: retryUnlessRefused,
  });
}
