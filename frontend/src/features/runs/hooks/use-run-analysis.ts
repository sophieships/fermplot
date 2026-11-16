'use client';

import { useQuery } from '@tanstack/react-query';
import { analysisAPI } from '@/lib/api/endpoints/analysis';
import { isAPIError } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';

// Query keys embed scopeKey so a workspace switch does not serve the previous workspace's rows.

export const ANALYSIS_RUN_PAGE_SIZE = 20;

export const ANALYSIS_READ_DENIED =
  "You no longer have access to this run's analysis in this workspace.";

// The 403 carries
// `detail: {"code": ...}`, an object the shared extractor cannot turn into a sentence.
export function analysisErrorMessage(error: unknown, permissionDenied: string): string {
  if (isAPIError(error) && error.status === 403) return permissionDenied;
  return getApiErrorMessage(error);
}

// `limit` is part of the key: every row carries its whole `results` tree, so the overview
// must not share the tab's page to render one line. The previous page of the same run is
// placeholder data so the pagination control does not unmount under the click that moved it.
export function useRunAnalysisRuns(
  runId: string,
  limit: number = ANALYSIS_RUN_PAGE_SIZE,
  offset: number = 0
) {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: runKeys.analysisRuns(scopeKey, runId, { limit, offset }),
    queryFn: () => analysisAPI.list({ run_id: runId, limit, offset }),
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === scopeKey && previousQuery.queryKey[2] === runId
        ? previous
        : undefined,
  });
}
