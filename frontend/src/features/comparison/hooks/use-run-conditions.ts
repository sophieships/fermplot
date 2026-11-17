'use client';

import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { readStudyUnitSelection } from '@/features/experiments/hooks/use-study-unit-selection';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { ValidationError } from '@/lib/api/errors';
import type { Condition } from '@/lib/validation/experiment-design.schema';
import type { RunSummary } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import type { RunCondition } from '../lib/run-color-slots';
import { type RunUnitAssignments, runConditions } from '../lib/run-conditions';

const NO_CONDITIONS: ReadonlyMap<string, RunCondition> = new Map();
const CONDITION_PAGE_SIZE = 200;

async function readStudyConditions(
  studyId: string,
  etag: string,
  signal: AbortSignal
): Promise<Map<string, Condition[]>> {
  const byUnit = new Map<string, Condition[]>();
  for (let offset = 0; ; offset += CONDITION_PAGE_SIZE) {
    const page = await experimentDesignAPI.conditions(
      studyId,
      { limit: CONDITION_PAGE_SIZE, offset },
      { signal }
    );
    if (page.etag !== etag)
      throw new ValidationError(
        'The experiment changed while loading its conditions. Refresh the comparison.',
        null
      );
    for (const assignment of page.data.assignments) {
      const held = byUnit.get(assignment.unit_id);
      if (held) held.push(assignment);
      else byUnit.set(assignment.unit_id, [assignment]);
    }
    if (
      page.data.assignments.length === 0 ||
      offset + page.data.assignments.length >= page.data.total
    )
      break;
  }
  return byUnit;
}

async function readRunConditions(
  homes: readonly [string, string][],
  signal: AbortSignal
): Promise<Map<string, RunCondition>> {
  const byStudy = new Map<string, Set<string>>();
  for (const [runId, studyId] of homes) {
    byStudy.set(studyId, (byStudy.get(studyId) ?? new Set()).add(runId));
  }
  const [catalog, ...studies] = await Promise.all([
    experimentDesignAPI.catalogUnits({ signal }),
    ...[...byStudy].map(async ([studyId, runIds]): Promise<RunUnitAssignments[]> => {
      const units = await readStudyUnitSelection(studyId, null, signal);
      const assignments = await readStudyConditions(studyId, units.etag, signal);
      return units.data
        .filter((unit) => unit.current_run_id !== null && runIds.has(unit.current_run_id))
        .map((unit) => ({
          runId: unit.current_run_id!,
          assignments: assignments.get(unit.id) ?? [],
        }));
    }),
  ]);
  const symbols = Object.fromEntries(catalog.map((unit) => [unit.id, unit.symbol]));
  return runConditions(studies.flat(), symbols);
}

/**
 * Each compared run's condition in its home study, read from the study design. Empty while it
 * loads and when it cannot be read: the runs then keep a color each.
 */
export function useRunConditions(
  runIds: readonly string[],
  runsById: ReadonlyMap<string, Pick<RunSummary, 'experiment_id'>>
): ReadonlyMap<string, RunCondition> {
  const { scopeKey } = useCurrentUser();
  const homes = useMemo(
    () =>
      runIds.flatMap((runId): [string, string][] => {
        const studyId = runsById.get(runId)?.experiment_id;
        return studyId ? [[runId, studyId]] : [];
      }),
    [runIds, runsById]
  );
  const query = useQuery({
    queryKey: ['run-conditions', scopeKey, homes],
    queryFn: ({ signal }) => readRunConditions(homes, signal),
    enabled: homes.length > 0,
    retry: false,
  });
  return query.data ?? NO_CONDITIONS;
}
