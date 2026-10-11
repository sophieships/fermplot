'use client';

import { useQuery } from '@tanstack/react-query';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { experimentEtag } from '@/lib/api/entity-tag';
import { APIError, ValidationError } from '@/lib/api/errors';
import { RunStatus } from '@/features/runs/types';
import { useCurrentUser } from '@/providers/auth-provider';
import { moveParentIds, type MoveDraft, type MoveReview } from '../lib/move-drafts';

export async function readMoveReview(rows: MoveDraft[], signal: AbortSignal): Promise<MoveReview> {
  const ids = moveParentIds(rows);
  const result: MoveReview = { parents: [], runs: [], units: [], references: {} };
  for (let offset = 0; offset < ids.length; offset += 4) {
    const parents = await Promise.all(
      ids.slice(offset, offset + 4).map((id) => experimentsAPI.get(id, { signal }))
    );
    result.parents.push(...parents);
  }
  for (let offset = 0; offset < rows.length; offset += 150) {
    const chunk = rows.slice(offset, offset + 150);
    const page = await runsAPI.list(
      {
        ids: chunk.map((row) => row.run.id),
        status: Object.values(RunStatus),
        limit: 150,
        offset: 0,
      },
      { signal }
    );
    if (page.total !== chunk.length || page.runs.length !== chunk.length)
      throw new APIError(404, 'Move selection unavailable');
    result.runs.push(...page.runs);
  }
  const destinations = [
    ...new Set(rows.flatMap((row) => (row.experimentId ? [row.experimentId] : []))),
  ].sort();
  for (const id of destinations) {
    const parent = result.parents.find((row) => row.id === id)!;
    const etag = experimentEtag({ id, record_revision: parent.record_revision });
    const references = await experimentActionsAPI.references(id, 0, false, { signal });
    if (references.etag !== etag || references.data.total !== references.data.references.length)
      throw new ValidationError('The destination changed while loading references.', null);
    result.references[id] = references.data.references;
    const unitIds = [
      ...new Set(rows.flatMap((row) => (row.experimentId === id && row.unit ? [row.unit.id] : []))),
    ];
    for (let offset = 0; offset < unitIds.length; offset += 200) {
      const chunk = unitIds.slice(offset, offset + 200);
      const units = await experimentDesignAPI.units(
        id,
        { unit_ids: chunk, include_retired: true, limit: 200, offset: 0 },
        { signal }
      );
      if (units.etag !== etag)
        throw new ValidationError('The destination changed while loading planned units.', null);
      if (units.data.total !== chunk.length || units.data.units.length !== chunk.length)
        throw new APIError(404, 'Move destinations unavailable');
      result.units.push(...units.data.units);
    }
  }
  for (let offset = 0; offset < ids.length; offset += 4) {
    const current = await Promise.all(
      ids.slice(offset, offset + 4).map((id) => experimentsAPI.get(id, { signal }))
    );
    if (
      current.some(
        (row) =>
          row.record_revision !==
          result.parents.find((parent) => parent.id === row.id)?.record_revision
      )
    )
      throw new ValidationError('The experiments changed while loading the move review.', null);
  }
  return result;
}
export function useMoveReview(rows: MoveDraft[], latestRevisionKey: string, enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  const selection = rows.map((row) => ({
    run_id: row.run.id,
    source: row.run.experiment_id,
    destination: row.experimentId,
    unit_id: row.unit?.id ?? null,
  }));
  return useQuery({
    queryKey: ['study-move-review', scopeKey, selection, latestRevisionKey],
    queryFn: ({ signal }) => readMoveReview(rows, signal),
    enabled: enabled && rows.length > 0,
    retry: false,
  });
}
