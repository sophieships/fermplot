import { useQuery } from '@tanstack/react-query';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import { experimentDesignAPI, type VersionedDesign } from '@/lib/api/endpoints/experiment-design';
import { APIError, isAccessRefusal, ValidationError } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';

async function* unitPages(id: string, selectedIds: readonly string[] | null, signal: AbortSignal) {
  let etag: string | null = null;
  for (let offset = 0; ; ) {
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
    if (chunk && (page.data.total !== chunk.length || page.data.units.length !== chunk.length))
      throw new APIError(404, 'Selected experiment units unavailable');
    yield page;
    offset += page.data.units.length;
    if (offset >= (selectedIds?.length ?? page.data.total)) break;
    if (!page.data.units.length)
      throw new ValidationError('The selected experiment page is incomplete.', null);
  }
}
export async function readStudyUnitSelection(
  id: string,
  selectedIds: readonly string[] | null,
  signal: AbortSignal
): Promise<VersionedDesign<PlannedUnit[]>> {
  const units: PlannedUnit[] = [];
  let etag = '';
  for await (const page of unitPages(id, selectedIds, signal)) {
    if (!selectedIds && page.data.total > 500)
      throw new ValidationError(
        'This experiment has more than 500 active units. Choose an explicit selection.',
        null
      );
    units.push(...page.data.units);
    etag = page.etag;
  }
  return { data: units, etag };
}
export async function readBoundChecks(id: string, runIds: string[], signal: AbortSignal) {
  const remaining = new Set(runIds);
  const matches: string[] = [];
  let etag = '';
  for await (const page of unitPages(id, null, signal)) {
    etag = page.etag;
    for (const unit of page.data.units) {
      const runId = unit.current_run_id;
      if (!runId || !remaining.has(runId)) continue;
      remaining.delete(runId);
      if (unit.confirmation_status === 'bound') matches.push(runId);
    }
    if (!remaining.size) break;
  }
  return { data: matches, etag };
}
export function useStudyUnitSelection(
  id: string,
  selectedIds: readonly string[] | null,
  revision: string,
  enabled: boolean,
  { keepOnRevisionChange = false } = {}
) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['experiment', scopeKey, id, 'design', 'unit-selection', selectedIds, revision],
    queryFn: ({ signal }) => readStudyUnitSelection(id, selectedIds, signal),
    placeholderData: (previous, query) =>
      keepOnRevisionChange &&
      query?.queryKey[1] === scopeKey &&
      query.queryKey[2] === id &&
      query.queryKey[5] === selectedIds &&
      !isAccessRefusal(query.state.error)
        ? previous
        : undefined,
    enabled: enabled && (selectedIds === null || selectedIds.length > 0),
    retry: false,
  });
}
