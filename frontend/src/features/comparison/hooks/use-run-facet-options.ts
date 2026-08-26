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

/**
 * The program and site values this workspace's runs actually carry.
 *
 * The Add-runs sheet filters by the same vocabulary the Runs list does, and that
 * vocabulary is the corpus's own — `GET /runs/facets` reports the values with a count, so
 * a filter can never offer a choice that matches nothing.
 *
 * Scoped by `scopeKey` like every other workspace-owned read: facets are counts over
 * workspace data, and a workspace switch must not serve the previous one's sites. A
 * failure leaves the two selects with only "any", which is what they open on anyway.
 */
export function useRunFacetOptions(): RunFacetOptions {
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
