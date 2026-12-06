'use client';

import { useQuery } from '@tanstack/react-query';
import { useActivePollInterval } from '@/hooks/use-active-poll-interval';
import { analysisChoicesAPI } from '@/lib/api/endpoints/analysis-choices';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import type { PreparedStudy } from '@/lib/api/endpoints/study-results';
import {
  type MatrixParams,
  type SummaryParams,
  studyResultsAPI,
} from '@/lib/api/endpoints/study-results';
import { retryUnlessRefused } from '@/lib/query-client';
import type { ConditionKind } from '@/lib/validation/experiment-design.schema';
import {
  type MatrixSort,
  type MatrixValueFilter,
  OpenPreparedRefreshStatusSchema,
} from '@/lib/validation/prepared-study.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { isJobActive } from './use-response-jobs';

export type MatrixSelection = {
  responseIds: readonly string[];
  referenceRunIds: readonly string[];
  limit: number;
  offset: number;
  factorVersionIds: readonly string[] | null;
  conditionKind: ConditionKind;
  sort: MatrixSort | null;
  groupBy: 'treatment' | null;
  valueFilter: MatrixValueFilter | null;
};

export const emptyMatrixSelection = (limit: number): MatrixSelection => ({
  responseIds: [],
  referenceRunIds: [],
  limit,
  offset: 0,
  factorVersionIds: null,
  conditionKind: 'planned',
  sort: null,
  groupBy: null,
  valueFilter: null,
});

/** The selection a frozen matrix was prepared under, so a snapshot never claims a live one. */
export function frozenMatrixSelection(matrix: PreparedStudy): MatrixSelection {
  return {
    responseIds: matrix.responses.map((response) => response.id),
    referenceRunIds: matrix.selection.reference_run_ids,
    limit: matrix.selection.limit,
    offset: matrix.selection.offset,
    factorVersionIds: matrix.selection.factor_version_ids ?? null,
    conditionKind: matrix.selection.condition_kind ?? 'planned',
    sort:
      matrix.selection.sort ??
      (matrix.selection.sort_response_id
        ? {
            kind: 'response',
            response_id: matrix.selection.sort_response_id,
            direction: matrix.selection.direction,
          }
        : null),
    groupBy: matrix.selection.group_by ?? null,
    valueFilter: matrix.selection.value_filter ?? null,
  };
}

/** Response defaults are omitted; an explicit empty factor list hides every factor column. */
export function matrixParams(selection: MatrixSelection): MatrixParams {
  return {
    ...(selection.responseIds.length ? { response_ids: [...selection.responseIds] } : {}),
    ...(selection.referenceRunIds.length
      ? { reference_run_ids: [...selection.referenceRunIds] }
      : {}),
    limit: selection.limit,
    offset: selection.offset,
    condition_kind: selection.conditionKind,
    ...(selection.factorVersionIds !== null
      ? { factor_version_ids: JSON.stringify(selection.factorVersionIds) }
      : {}),
    ...(selection.sort ? { sort: JSON.stringify(selection.sort) } : {}),
    ...(selection.groupBy ? { group_by: selection.groupBy } : {}),
    ...(selection.valueFilter ? { value_filter: JSON.stringify(selection.valueFilter) } : {}),
  };
}

export function summaryParams(
  selection: MatrixSelection,
  factor: { factorId: string; conditionKind: ConditionKind; secondFactorId?: string } | null
): SummaryParams {
  return {
    ...(selection.responseIds.length ? { response_ids: [...selection.responseIds] } : {}),
    ...(selection.referenceRunIds.length
      ? { reference_run_ids: [...selection.referenceRunIds] }
      : {}),
    limit: selection.limit,
    offset: selection.offset,
    ...(factor
      ? {
          factor_id: factor.factorId,
          condition_kind: factor.conditionKind,
          ...(factor.secondFactorId ? { second_factor_id: factor.secondFactorId } : {}),
        }
      : {}),
  };
}

export function updateMatrixSelection(
  current: MatrixSelection,
  next: Partial<MatrixSelection>
): MatrixSelection {
  const updated = { ...current, ...next, offset: next.offset ?? 0 };
  if (next.conditionKind && next.conditionKind !== current.conditionKind) {
    updated.factorVersionIds = null;
    if (updated.sort?.kind === 'factor') updated.sort = null;
    if (updated.valueFilter?.kind === 'factor') updated.valueFilter = null;
  }
  for (const field of ['sort', 'valueFilter'] as const) {
    const target = updated[field];
    if (
      (target?.kind === 'factor' &&
        updated.factorVersionIds !== null &&
        !updated.factorVersionIds.includes(target.factor_version_id)) ||
      (target?.kind === 'response' &&
        next.responseIds !== undefined &&
        !next.responseIds.includes(target.response_id))
    ) {
      updated[field] = null;
    }
  }
  return updated;
}

function revisionKey(experiment: Experiment) {
  return `${experiment.record_revision}:${experiment.context_revision}`;
}

/** True while any cell still names a job that can change the value it shows. */
function awaitsJobs(study: PreparedStudy | undefined): boolean {
  return Boolean(
    study?.rows.some((row) =>
      row.cells.some(
        (cell) =>
          OpenPreparedRefreshStatusSchema.safeParse(cell.refresh?.status).success ||
          (cell.latest_job !== null && isJobActive(cell.latest_job))
      )
    )
  );
}

export function useStudyMatrix(
  experiment: Experiment,
  selection: MatrixSelection,
  enabled: boolean
) {
  const { scopeKey } = useCurrentUser();
  const interval = useActivePollInterval();
  const params = matrixParams(selection);
  return useQuery({
    queryKey: ['experiment', scopeKey, experiment.id, 'matrix', revisionKey(experiment), params],
    queryFn: ({ signal }) => studyResultsAPI.matrix(experiment.id, params, { signal }),
    enabled,
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
    // A queued cell keeps its old value until its job finishes, and nothing else tells the
    // matrix that it did, so it follows the jobs it is waiting on and stops when they end.
    refetchInterval: (query) => interval(awaitsJobs(query.state.data)),
  });
}

export function useStudySummary(
  experiment: Experiment,
  selection: MatrixSelection,
  factor: { factorId: string; conditionKind: ConditionKind; secondFactorId?: string } | null,
  enabled: boolean
) {
  const { scopeKey } = useCurrentUser();
  const params = summaryParams(selection, factor);
  return useQuery({
    queryKey: ['experiment', scopeKey, experiment.id, 'summary', revisionKey(experiment), params],
    queryFn: ({ signal }) => studyResultsAPI.summary(experiment.id, params, { signal }),
    enabled,
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
  });
}

export function useStudyEffects(experiment: Experiment, enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['experiment', scopeKey, experiment.id, 'effects', revisionKey(experiment)],
    queryFn: ({ signal }) => studyResultsAPI.effects(experiment.id, { signal }),
    enabled,
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
  });
}

export function useStudyEffectChoices(enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['analysis-choices', scopeKey],
    queryFn: ({ signal }) => analysisChoicesAPI.list({ signal }),
    enabled,
    retry: retryUnlessRefused,
    staleTime: Infinity,
  });
}

export function useStudyReferences(experimentId: string, enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['experiment', scopeKey, experimentId, 'results-references'],
    queryFn: ({ signal }) => experimentActionsAPI.references(experimentId, 0, false, { signal }),
    enabled,
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
  });
}
