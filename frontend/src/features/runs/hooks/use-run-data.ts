'use client';

import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { z } from 'zod';
import { type RunDataSelection, runDataQueryKey } from '@/features/runs/lib/run-data-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { isAPIError } from '@/lib/api/errors';
import { assayResultsAPI, type BoundedListResult, samplesAPI } from '@/lib/api/endpoints/samples';
import { logError } from '@/lib/error-utils';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { RunDataResponse, RunDataVariable } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { useCurrentUser } from '@/providers/auth-provider';

const RevisionMismatchSchema = z.object({
  detail: z.object({
    code: z.literal('run_data_revision_mismatch'),
    current_data_revision: z.string().regex(/^(0|[1-9]\d*)$/),
  }),
});

export interface RunOverlayState {
  results: AssayResultRead[];
  samples: SampleRead[];
  resultTotal: number;
  sampleTotal: number;
  resultsTruncated: boolean;
  samplesTruncated: boolean;
  resultsUnavailable: boolean;
  samplesUnavailable: boolean;
}

export interface UseRunDataResult {
  data: RunDataResponse | null;
  /** Metric identities discovered by the initial unbounded read. */
  availableVariables: readonly RunDataVariable[];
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
  resultsUnavailable: false,
  samplesUnavailable: false,
};

/** Whether any part of the assay overlay is missing or short. */
export function overlayIsIncomplete(overlay: RunOverlayState): boolean {
  return (
    overlay.resultsTruncated ||
    overlay.samplesTruncated ||
    overlay.resultsUnavailable ||
    overlay.samplesUnavailable
  );
}

/** Revision-addressed curated data plus the two fail-soft assay overlay reads. */
export function useRunData(
  runId: string,
  dataRevision: DataRevision,
  params: Omit<RunDataSelection, 'rev'> = {},
  onRevisionMismatch?: (dataRevision: DataRevision) => void
): UseRunDataResult {
  const { scopeKey } = useCurrentUser();
  const selection: RunDataSelection = {
    max_points: 1000,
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
          const mismatch = RevisionMismatchSchema.safeParse(error.body);
          if (mismatch.success) {
            onRevisionMismatch?.(mismatch.data.detail.current_data_revision as DataRevision);
          }
        }
        if (!signal.aborted) logError(error, { runId, dataRevision, operation: 'fetchData' });
        throw error;
      }
    },
    // A new revision or window must not blank a chart the reader is using.
    placeholderData: keepPreviousData,
    staleTime: Number.POSITIVE_INFINITY,
  });

  const [overlay, setOverlay] = useState<RunOverlayState>(NO_OVERLAY);
  const [availableState, setAvailableState] = useState<{
    runId: string;
    variables: readonly RunDataVariable[];
  }>({ runId, variables: [] });
  const overlayGeneration = useRef(0);

  useEffect(() => {
    if (
      query.data &&
      selection.metrics === undefined &&
      selection.start_hours === undefined &&
      selection.end_hours === undefined
    ) {
      setAvailableState({ runId, variables: query.data.variables });
    }
  }, [query.data, runId, selection.end_hours, selection.metrics, selection.start_hours]);

  const loadOverlay = useCallback(async () => {
    const generation = ++overlayGeneration.current;
    const [results, samples] = await Promise.all([
      assayResultsAPI
        .listAllRun(runId)
        .then((result) => ({ result, unavailable: false }))
        .catch((error) => {
          logError(error, { runId, dataRevision, operation: 'fetchAssayOverlay' });
          return {
            result: {
              items: [],
              total: 0,
              truncated: false,
            } satisfies BoundedListResult<AssayResultRead>,
            unavailable: true,
          };
        }),
      samplesAPI
        .listAllRun(runId)
        .then((result) => ({ result, unavailable: false }))
        .catch((error) => {
          logError(error, { runId, dataRevision, operation: 'fetchSampleOverlay' });
          return {
            result: {
              items: [],
              total: 0,
              truncated: false,
            } satisfies BoundedListResult<SampleRead>,
            unavailable: true,
          };
        }),
    ]);
    if (generation !== overlayGeneration.current) return;
    setOverlay({
      results: results.result.items,
      samples: samples.result.items,
      resultTotal: results.result.total,
      sampleTotal: samples.result.total,
      resultsTruncated: results.result.truncated,
      samplesTruncated: samples.result.truncated,
      resultsUnavailable: results.unavailable,
      samplesUnavailable: samples.unavailable,
    });
  }, [runId, dataRevision]);

  useEffect(() => {
    setOverlay(NO_OVERLAY);
    void loadOverlay();
    return () => {
      overlayGeneration.current += 1;
    };
  }, [loadOverlay]);

  return {
    data: query.data ?? null,
    availableVariables: availableState.runId === runId ? availableState.variables : [],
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
