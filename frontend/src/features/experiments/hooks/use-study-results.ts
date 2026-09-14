'use client';

import { useQuery } from '@tanstack/react-query';
import {
  type MatrixParams,
  type SummaryParams,
  studyResultsAPI,
} from '@/lib/api/endpoints/study-results';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { retryUnlessRefused } from '@/lib/query-client';
import type { ConditionKind } from '@/lib/validation/experiment-design.schema';
import type { Experiment } from '@/lib/validation/experiments.schema';
import type { PreparedStudy, SortDirection } from '@/lib/validation/prepared-study.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { isJobActive, useActivePollInterval } from './use-response-jobs';

export type MatrixSelection = {
  responseIds: readonly string[];
  referenceRunIds: readonly string[];
  limit: number;
  offset: number;
  sortResponseId: string | null;
  direction: SortDirection;
};

export const emptyMatrixSelection = (limit: number): MatrixSelection => ({
  responseIds: [],
  referenceRunIds: [],
  limit,
  offset: 0,
  sortResponseId: null,
  direction: 'asc',
});

/** The selection a frozen matrix was prepared under, so a snapshot never claims a live one. */
export function frozenMatrixSelection(matrix: PreparedStudy): MatrixSelection {
  return {
    responseIds: matrix.responses.map((response) => response.id),
    referenceRunIds: matrix.selection.reference_run_ids,
    limit: matrix.selection.limit,
    offset: matrix.selection.offset,
    sortResponseId: matrix.selection.sort_response_id,
    direction: matrix.selection.direction,
  };
}

/** An omitted list is the server's own default, so an empty choice must not become `[]`. */
export function matrixParams(selection: MatrixSelection): MatrixParams {
  return {
    ...(selection.responseIds.length ? { response_ids: [...selection.responseIds] } : {}),
    ...(selection.referenceRunIds.length
      ? { reference_run_ids: [...selection.referenceRunIds] }
      : {}),
    limit: selection.limit,
    offset: selection.offset,
    ...(selection.sortResponseId
      ? { sort_response_id: selection.sortResponseId, direction: selection.direction }
      : {}),
  };
}

export function summaryParams(
  selection: MatrixSelection,
  factor: { factorId: string; conditionKind: ConditionKind } | null
): SummaryParams {
  const params = matrixParams(selection);
  delete params.sort_response_id;
  delete params.direction;
  return {
    ...params,
    ...(factor ? { factor_id: factor.factorId, condition_kind: factor.conditionKind } : {}),
  };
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
          cell.refresh?.status === 'queued' ||
          cell.refresh?.status === 'running' ||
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
  factor: { factorId: string; conditionKind: ConditionKind } | null,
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
