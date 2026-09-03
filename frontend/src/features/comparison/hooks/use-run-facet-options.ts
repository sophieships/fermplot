'use client';

import { useQuery } from '@tanstack/react-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';

export interface FacetOption {
  value: string;
  label: string;
}

export interface RunFacetOptions {
  program: FacetOption[];
  site: FacetOption[];
}

/** Program and site values this workspace's runs carry, scoped by `scopeKey` so a workspace switch does not serve the previous one's. */
export function useRunFacetOptions({
  enabled = true,
}: {
  enabled?: boolean;
} = {}): RunFacetOptions {
  const { scopeKey } = useCurrentUser();
  const query = useQuery({
    queryKey: ['run-facets', scopeKey],
    queryFn: async () => {
      try {
        return await runsAPI.facets();
      } catch (error) {
        logError(error, { operation: 'fetchRunFacets' });
        throw error;
      }
    },
    staleTime: 5 * 60 * 1000,
    // Only while the sheet is open: a facets read per page load pays for a list nobody opened.
    enabled,
  });

  const facets = query.data?.facets;
  return {
    program: toOptions(facets?.program.buckets),
    site: toOptions(facets?.site.buckets),
  };
}

function toOptions(buckets: readonly { value: string | number }[] | undefined): FacetOption[] {
  return (buckets ?? []).map((bucket) => ({
    value: String(bucket.value),
    label: String(bucket.value),
  }));
}
