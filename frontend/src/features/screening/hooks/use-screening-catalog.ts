'use client';

import { useQuery } from '@tanstack/react-query';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { unitsAPI } from '@/lib/api/endpoints/units';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

/** The metrics a column may name. A mapping binds catalogue identities the file cannot create. */
export function useScreeningMetrics(search: string, enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  const params = { search: search.trim() || undefined, offset: 0, limit: 50, include_unreviewed: true };
  return useQuery({
    queryKey: ['screening-metrics', scopeKey, params],
    queryFn: ({ signal }) => metricsAPI.list(params, { signal, cache: 'no-store' }),
    enabled,
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
  });
}

export function useScreeningUnits(enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['screening-units', scopeKey],
    queryFn: ({ signal }) => unitsAPI.list({ signal }),
    enabled,
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
  });
}
