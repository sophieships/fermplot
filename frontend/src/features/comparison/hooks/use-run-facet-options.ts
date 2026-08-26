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
 *
 * @param enabled whether the read should run at all — the sheet passes its own open state.
 */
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
    // Only while the control that offers them is on screen: the Add-runs sheet spends
    // most of a session closed, and a facets read per page load pays for a list nobody
    // has opened.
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
