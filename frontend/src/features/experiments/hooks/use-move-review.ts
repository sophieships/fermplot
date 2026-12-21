import { useQuery } from '@tanstack/react-query';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { experimentEtag } from '@/lib/api/entity-tag';
import { APIError, ValidationError } from '@/lib/api/errors';
import { RunStatus } from '@/lib/run-status';
import { useCurrentUser } from '@/providers/auth-provider';
import { type MoveDraft, type MoveReview, moveParentIds } from '../lib/move-drafts';
import { readBoundChecks } from './use-study-unit-selection';

export async function readMoveReview(rows: MoveDraft[], signal: AbortSignal) {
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
  const confirmationRuns: string[] = [];
  for (const parent of result.parents) {
    const { id } = parent;
    const etag = experimentEtag(parent);
    const outgoing = result.runs.filter((run) => run.experiment_id === id);
    if (outgoing.length) {
      const checks = await readBoundChecks(
        id,
        outgoing.map((run) => run.id),
        signal
      );
      if (checks.etag !== etag)
        throw new ValidationError('The source changed while loading planned units.', null);
      confirmationRuns.push(...checks.data);
    }
    if (!rows.some((row) => row.experimentId === id)) continue;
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
  return { ...result, confirmationRuns };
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
