'use client';

import { useQuery } from '@tanstack/react-query';
import { experimentDesignAPI, type VersionedDesign } from '@/lib/api/endpoints/experiment-design';
import { ValidationError } from '@/lib/api/errors';
import { retryUnlessRefused } from '@/lib/query-client';
import type { Condition, FactorPage } from '@/lib/validation/experiment-design.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { DESIGN_PAGE_SIZE } from '../lib/design-utils';

export function useDesignFactors(
  id: string,
  offset: number,
  includeRetired: boolean,
  enabled: boolean
) {
  const { scopeKey } = useCurrentUser();
  const params = { offset, limit: DESIGN_PAGE_SIZE, include_retired: includeRetired };
  return useQuery({
    queryKey: ['experiment', scopeKey, id, 'design', 'factors', params],
    queryFn: ({ signal }) => experimentDesignAPI.factors(id, params, { signal }),
    enabled,
    retry: retryUnlessRefused,
  });
}
export function useDesignUnits(
  id: string,
  offset: number,
  includeRetired: boolean,
  enabled: boolean
) {
  const { scopeKey } = useCurrentUser();
  const params = { offset, limit: DESIGN_PAGE_SIZE, include_retired: includeRetired };
  return useQuery({
    queryKey: ['experiment', scopeKey, id, 'design', 'units', params],
    queryFn: ({ signal }) => experimentDesignAPI.units(id, params, { signal }),
    enabled,
    retry: retryUnlessRefused,
  });
}
export function useDesignCatalog(enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['design-unit-catalog', scopeKey],
    queryFn: ({ signal }) => experimentDesignAPI.catalogUnits({ signal }),
    enabled,
    retry: retryUnlessRefused,
  });
}
export type ConditionMatrix = { assignments: Condition[]; factors: FactorPage['factors'] };
export async function readConditionMatrix(
  id: string,
  unitId: string,
  factors: VersionedDesign<FactorPage>,
  signal: AbortSignal
): Promise<VersionedDesign<ConditionMatrix>> {
  const assignments: Condition[] = [];
  // Filter each visible factor: a unit's retained retired-factor values may exceed a list page.
  // An incomplete unfiltered page cannot establish that an active factor has no assignment.
  for (let offset = 0; offset < factors.data.factors.length; offset += 4) {
    const group = factors.data.factors.slice(offset, offset + 4);
    const pages = await Promise.all(
      group.map((factor) =>
        experimentDesignAPI.conditions(
          id,
          { unit_id: unitId, factor_id: factor.id, limit: 2, offset: 0 },
          { signal }
        )
      )
    );
    for (const page of pages) {
      if (page.etag !== factors.etag || page.data.total !== page.data.assignments.length)
        throw new ValidationError(
          'The experiment changed while loading its conditions. Refresh the design.',
          null
        );
      assignments.push(...page.data.assignments);
    }
  }
  return { data: { assignments, factors: factors.data.factors }, etag: factors.etag };
}
export function useConditionMatrix(
  id: string,
  unitId: string | null,
  factors: VersionedDesign<FactorPage> | undefined,
  enabled: boolean
) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: [
      'experiment',
      scopeKey,
      id,
      'design',
      'condition-matrix',
      unitId,
      factors?.etag,
      factors?.data.factors.map((factor) => factor.id),
    ],
    queryFn: ({ signal }) => readConditionMatrix(id, unitId!, factors!, signal),
    enabled: enabled && Boolean(unitId && factors),
    retry: false,
  });
}
