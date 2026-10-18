'use client';

import { useQuery } from '@tanstack/react-query';
import { unitsAPI } from '@/lib/api/endpoints/units';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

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
