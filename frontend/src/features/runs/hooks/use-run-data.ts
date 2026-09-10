'use client';

import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { z } from 'zod';
import {
  DEFAULT_RUN_DATA_MAX_POINTS,
  type RunDataSelection,
  runDataQueryKey,
} from '@/features/runs/lib/run-data-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';
import { logError } from '@/lib/error-utils';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { RunDataResponse, RunDataVariable } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { useCurrentUser } from '@/providers/auth-provider';

const RevisionMismatchDetailSchema = z.object({
  code: z.literal('run_data_revision_mismatch'),
  current_data_revision: z.string().regex(/^(0|[1-9]\d*)$/),
  current_catalog_fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
});

export interface RunOverlayState {
  results: AssayResultRead[];
  samples: SampleRead[];
  resultTotal: number;
  sampleTotal: number;
  resultsTruncated: boolean;
  samplesTruncated: boolean;
}

export interface UseRunDataResult {
  data: RunDataResponse | null;
  availableVariables: readonly RunDataVariable[];
  availableAssays: readonly AssayResultRead[];
  overlay: RunOverlayState;
  loading: boolean;
  refreshing: boolean;
  error: string | null;
  reload: () => void;
}

const NO_OVERLAY: RunOverlayState = {
  results: [],
  samples: [],
  resultTotal: 0,
  sampleTotal: 0,
  resultsTruncated: false,
  samplesTruncated: false,
};

export function overlayIsIncomplete(overlay: RunOverlayState): boolean {
  return overlay.resultsTruncated || overlay.samplesTruncated;
}

export function useRunData(
  runId: string,
  dataRevision: DataRevision,
  params: Omit<RunDataSelection, 'rev'> = {},
  onRevisionMismatch?: (dataRevision: DataRevision, catalogFingerprint?: string) => void
): UseRunDataResult {
  const { scopeKey } = useCurrentUser();
  const selection: RunDataSelection = {
    max_points: DEFAULT_RUN_DATA_MAX_POINTS,
    ...params,
    rev: dataRevision,
  };
  const query = useQuery({
    queryKey: runDataQueryKey(scopeKey, runId, selection),
    queryFn: async ({ signal }) => {
      try {
        return await runsAPI.getData(runId, selection, { signal });
      } catch (error) {
        if (isAPIError(error) && error.status === 409) {
          const mismatch = problemDetail(error.body, RevisionMismatchDetailSchema);
          if (mismatch !== null) {
            onRevisionMismatch?.(
              mismatch.current_data_revision as DataRevision,
              mismatch.current_catalog_fingerprint
            );
          }
        }
        if (!signal.aborted) logError(error, { runId, dataRevision, operation: 'fetchData' });
        throw error;
      }
    },
    // A new revision or window must not blank a chart the reader is using.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === scopeKey && previous?.run_id === runId ? previous : undefined,
    staleTime: Number.POSITIVE_INFINITY,
  });

  const [availableState, setAvailableState] = useState<{
    runId: string;
    variables: readonly RunDataVariable[];
    assays: readonly AssayResultRead[];
  }>({ runId, variables: [], assays: [] });

  useEffect(() => {
    if (
      query.data &&
      selection.metrics === undefined &&
      selection.start_hours === undefined &&
      selection.end_hours === undefined
    ) {
      setAvailableState({
        runId,
        variables: query.data.variables,
        assays: query.data.assay_results,
      });
    }
  }, [query.data, runId, selection.end_hours, selection.metrics, selection.start_hours]);

  const dataset = query.data;
  const overlay: RunOverlayState = dataset
    ? {
        ...NO_OVERLAY,
        results: dataset.assay_results,
        samples: dataset.samples,
        resultTotal: dataset.assay_result_total,
        sampleTotal: dataset.sample_total,
        resultsTruncated: dataset.assay_results.length < dataset.assay_result_total,
        samplesTruncated: dataset.samples.length < dataset.sample_total,
      }
    : NO_OVERLAY;

  return {
    data: query.data ?? null,
    availableVariables: availableState.runId === runId ? availableState.variables : [],
    availableAssays: availableState.runId === runId ? availableState.assays : [],
    overlay,
    loading: query.isPending,
    refreshing: query.isFetching && !query.isPending,
    error:
      query.error instanceof Error
        ? query.error.message
        : query.isError
          ? 'Failed to load run data'
          : null,
    reload: () => void query.refetch(),
  };
}
