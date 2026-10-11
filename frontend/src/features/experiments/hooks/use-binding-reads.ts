'use client';

import { useQuery } from '@tanstack/react-query';
import { experimentEtag } from '@/lib/api/entity-tag';
import { experimentDesignAPI, type VersionedDesign } from '@/lib/api/endpoints/experiment-design';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { RunStatus } from '@/features/runs/types';
import { APIError, ValidationError } from '@/lib/api/errors';
import { retryUnlessRefused } from '@/lib/query-client';
import type { PlannedUnit } from '@/lib/validation/experiment-design.schema';
import type { RunSummary } from '@/lib/validation/runs.schema';
import type { ExperimentDetail } from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import type { BindingDraft } from '../lib/binding-drafts';
import { DESIGN_PAGE_SIZE } from '../lib/design-utils';

const REVIEW_CHUNK_SIZE = 150;

export function useUnassignedRuns(search: string, offset: number, enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  const params = {
    unassigned: true,
    ...(search.trim() ? { search: search.trim() } : {}),
    offset,
    limit: DESIGN_PAGE_SIZE,
    sort: 'name' as const,
    order: 'asc' as const,
  };
  return useQuery({
    queryKey: ['binding-runs', scopeKey, params],
    queryFn: ({ signal }) => runsAPI.list(params, { signal }),
    enabled,
    retry: retryUnlessRefused,
  });
}
export type MembershipReview = {
  experiment: ExperimentDetail;
  runs: { run: RunSummary; unit: PlannedUnit | null }[];
};
export async function readMembershipReview(
  id: string,
  drafts: Pick<BindingDraft, 'run' | 'unit'>[],
  signal: AbortSignal
): Promise<VersionedDesign<MembershipReview>> {
  const experiment = await experimentsAPI.get(id, { signal });
  const etag = experimentEtag({ id, record_revision: experiment.record_revision });
  const selected = new Map<string, RunSummary>(),
    selectedUnits = new Map<string, PlannedUnit>();
  const chunks: Pick<BindingDraft, 'run' | 'unit'>[][] = [];
  for (let offset = 0; offset < drafts.length; offset += REVIEW_CHUNK_SIZE)
    chunks.push(drafts.slice(offset, offset + REVIEW_CHUNK_SIZE));
  for (let offset = 0; offset < chunks.length; offset += 2) {
    await Promise.all(
      chunks.slice(offset, offset + 2).map(async (chunk) => {
        const unitIds = Array.from(
          new Set(chunk.flatMap((row) => (row.unit ? [row.unit.id] : [])))
        );
        const [runPage, unitPage] = await Promise.all([
          runsAPI.list(
            {
              ids: chunk.map((row) => row.run.id),
              status: Object.values(RunStatus),
              offset: 0,
              limit: REVIEW_CHUNK_SIZE,
            },
            { signal }
          ),
          unitIds.length
            ? experimentDesignAPI.units(
                id,
                { unit_ids: unitIds, include_retired: true, limit: REVIEW_CHUNK_SIZE, offset: 0 },
                { signal }
              )
            : null,
        ]);
        if (runPage.total !== chunk.length || runPage.runs.length !== chunk.length)
          throw new APIError(404, 'Assignment context unavailable');
        for (const run of runPage.runs) selected.set(run.id, run);
        if (unitPage) {
          if (unitPage.etag !== etag || unitPage.data.total !== unitPage.data.units.length)
            throw new ValidationError('The experiment changed while loading assignments.', null);
          for (const unit of unitPage.data.units) selectedUnits.set(unit.id, unit);
        }
      })
    );
  }
  const current = await experimentsAPI.get(id, { signal });
  if (current.record_revision !== experiment.record_revision)
    throw new ValidationError('The experiment changed while loading assignments.', null);
  const runs = drafts.map((draft) => ({
    run: selected.get(draft.run.id)!,
    unit: draft.unit ? (selectedUnits.get(draft.unit.id) ?? null) : null,
  }));
  return { data: { experiment: current, runs }, etag };
}
