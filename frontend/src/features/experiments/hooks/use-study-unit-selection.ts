'use client';

import { useQuery } from '@tanstack/react-query';
import { experimentDesignAPI, type VersionedDesign } from '@/lib/api/endpoints/experiment-design';
import { APIError, ValidationError } from '@/lib/api/errors';
import type { PlannedUnit } from '@/lib/validation/experiment-design.schema';
import { useCurrentUser } from '@/providers/auth-provider';

export async function readStudyUnitSelection(
  id: string,
  selectedIds: readonly string[] | null,
  signal: AbortSignal
): Promise<VersionedDesign<PlannedUnit[]>> {
  const units: PlannedUnit[] = [];
  let etag: string | null = null;
  for (let offset = 0; ; offset += 200) {
    const chunk = selectedIds?.slice(offset, offset + 200);
    const page = await experimentDesignAPI.units(
      id,
      {
        limit: 200,
        offset: selectedIds ? 0 : offset,
        include_retired: false,
        ...(chunk ? { unit_ids: chunk } : {}),
      },
      { signal }
    );
    if (etag && etag !== page.etag)
      throw new ValidationError(
        'The experiment changed while loading selected units. Reload the selection.',
        null
      );
    etag = page.etag;
    if (!selectedIds && page.data.total > 500)
      throw new ValidationError(
        'This experiment has more than 500 active units. Choose an explicit selection.',
        null
      );
    if (chunk && (page.data.total !== chunk.length || page.data.units.length !== chunk.length))
      throw new APIError(404, 'Selected experiment units unavailable');
    units.push(...page.data.units);
    if (
      selectedIds
        ? offset + 200 >= selectedIds.length
        : offset + page.data.units.length >= page.data.total
    )
      break;
    if (!page.data.units.length)
      throw new ValidationError('The selected experiment page is incomplete.', null);
  }
  return { data: units, etag: etag! };
}
export function useStudyUnitSelection(
  id: string,
  selectedIds: readonly string[] | null,
  revision: string,
  enabled: boolean
) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['experiment', scopeKey, id, 'design', 'unit-selection', selectedIds, revision],
    queryFn: ({ signal }) => readStudyUnitSelection(id, selectedIds, signal),
    enabled: enabled && (selectedIds === null || selectedIds.length > 0),
    retry: false,
  });
}
