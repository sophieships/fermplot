import { useQuery } from '@tanstack/react-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';

export interface FacetOption {
  value: string;
  label: string;
}

export interface RunFacetOptions {
  seedSource: FacetOption[];
  program: FacetOption[];
  site: FacetOption[];
}

/** Run filters in this workspace, scoped by `scopeKey` so a workspace switch does not serve the previous one's. */
export function useRunFacetOptions({
  enabled = true,
}: {
  enabled?: boolean;
} = {}): RunFacetOptions {
  const { scopeKey } = useCurrentUser();
  const query = useQuery({
    queryKey: ['run-facets', scopeKey],
    queryFn: () => runsAPI.facets(),
    staleTime: 5 * 60 * 1000,
    // Only while the sheet is open: a facets read per page load pays for a list nobody opened.
    enabled,
  });

  const facets = query.data?.facets;
  return {
    seedSource: toOptions(facets?.seed_source?.buckets),
    program: toOptions(facets?.program.buckets),
    site: toOptions(facets?.site.buckets),
  };
}

function toOptions(
  buckets: readonly { value: string | number; label?: string | null }[] | undefined
): FacetOption[] {
  return (buckets ?? []).map((bucket) => ({
    value: String(bucket.value),
    label: bucket.label ?? String(bucket.value),
  }));
}
