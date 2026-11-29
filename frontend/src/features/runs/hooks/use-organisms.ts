'use client';

import { useQuery } from '@tanstack/react-query';
import { organismsAPI } from '@/lib/api/endpoints/organisms';
import type { Organism } from '@/lib/validation/organisms.schema';
import { organismsKey } from '../lib/query-keys';

const PAGE_LIMIT = 200;

async function listActiveOrganisms(signal: AbortSignal): Promise<Organism[]> {
  const organisms: Organism[] = [];
  for (;;) {
    const page = await organismsAPI.list(
      { limit: PAGE_LIMIT, offset: organisms.length },
      { signal }
    );
    organisms.push(...page.organisms);
    if (page.organisms.length === 0 || organisms.length >= page.total) return organisms;
  }
}

export function useOrganisms() {
  return useQuery({
    queryKey: organismsKey(),
    queryFn: ({ signal }) => listActiveOrganisms(signal),
    staleTime: 30 * 60 * 1000,
  });
}
