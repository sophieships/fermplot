'use client';

import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useRef } from 'react';
import { z } from 'zod';
import {
  DEFAULT_RUN_DATA_MAX_POINTS,
  type RunDataSelection,
  runDataQueryKey,
} from '@/features/runs/lib/run-data-query';
import {
  runsAPI,
  type RunAssayResult,
  type RunDataResponse,
  type RunDataVariable,
  type RunEligibilityExclusion,
} from '@/lib/api/endpoints/runs';
import { isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { SampleRead } from '@/lib/validation/samples.schema';
import { useCurrentUser } from '@/providers/auth-provider';

const RevisionMismatchDetailSchema = z.object({
  code: z.literal('run_data_revision_mismatch'),
  current_data_revision: z.string().regex(/^(0|[1-9]\d*)$/),
  current_catalog_fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
});

export interface RunOverlayState {
  results: RunAssayResult[];
  samples: SampleRead[];
  resultTotal: number;
  sampleTotal: number;
  resultsTruncated: boolean;
  samplesTruncated: boolean;
}

export interface UseRunDataResult {
  data: RunDataResponse | null;
  availableVariables: readonly RunDataVariable[];
  availableExclusions: readonly RunEligibilityExclusion[];
  availableAssayExclusions: readonly RunEligibilityExclusion[];
  availableAssays: readonly RunAssayResult[];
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

function plottedAssays(dataset: RunDataResponse): RunAssayResult[] {
  return [...dataset.assay_results, ...(dataset.assay_censored_results ?? [])];
}

export function overlayIsIncomplete(overlay: RunOverlayState): boolean {
  return overlay.resultsTruncated || overlay.samplesTruncated;
}

export function useRunData(
  runId: string,
  dataRevision: DataRevision,
  params: Omit<RunDataSelection, 'rev'> = {},
  onRevisionMismatch?: (dataRevision?: DataRevision, catalogFingerprint?: string) => void
): UseRunDataResult {
  const { scopeKey } = useCurrentUser();
  const selection: RunDataSelection = {
    max_points: DEFAULT_RUN_DATA_MAX_POINTS,
    ...params,
    rev: dataRevision,
  };
  const queryFn = async (read: RunDataSelection, signal: AbortSignal) => {
    try {
      return await runsAPI.getData(runId, read, { signal });
    } catch (error) {
      if (isAPIError(error) && error.status === 409) {
        const mismatch = problemDetail(error.body, RevisionMismatchDetailSchema);
        // Both identities the client sent are current, so the server release changed;
        // only a fresh run detail record names the new one.
        if (
          mismatch?.current_data_revision === read.rev &&
          mismatch.current_catalog_fingerprint === read.catalog
        ) {
          onRevisionMismatch?.();
        } else if (mismatch !== null) {
          onRevisionMismatch?.(
            mismatch.current_data_revision as DataRevision,
            mismatch.current_catalog_fingerprint
          );
        }
      }
      throw error;
    }
  };
  const query = useQuery({
    queryKey: runDataQueryKey(scopeKey, runId, selection),
    queryFn: ({ signal }) => queryFn(selection, signal),
    // A new revision or window must not blank a chart the reader is using.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === scopeKey && previous?.run_id === runId ? previous : undefined,
    staleTime: Number.POSITIVE_INFINITY,
  });
  const manifestSelection = { ...selection };
  delete manifestSelection.metrics;
  delete manifestSelection.start_hours;
  delete manifestSelection.end_hours;
  const manifest = useQuery({
    queryKey: runDataQueryKey(scopeKey, runId, manifestSelection),
    queryFn: ({ signal }) => queryFn(manifestSelection, signal),
    staleTime: Number.POSITIVE_INFINITY,
  });
  const lastPair = useRef<{
    scopeKey: string;
    dataset: RunDataResponse;
    manifest: RunDataResponse;
  } | null>(null);
  const pair =
    query.data && manifest.data && query.data.data_revision === manifest.data.data_revision
      ? { scopeKey, dataset: query.data, manifest: manifest.data }
      : lastPair.current?.scopeKey === scopeKey && lastPair.current.dataset.run_id === runId
        ? lastPair.current
        : null;
  useEffect(() => {
    lastPair.current = pair;
  });
  const dataset = pair?.dataset;
  const error = query.error ?? manifest.error;
  const snapshot = pair?.manifest;
  const results = useMemo(() => (dataset ? plottedAssays(dataset) : []), [dataset]);
  const availableAssays = useMemo(() => (snapshot ? plottedAssays(snapshot) : []), [snapshot]);
  const overlay: RunOverlayState = dataset
    ? {
        ...NO_OVERLAY,
        results,
        samples: dataset.samples,
        resultTotal: dataset.assay_result_total + dataset.assay_censored_total,
        sampleTotal: dataset.sample_total,
        resultsTruncated:
          dataset.assay_results.length < dataset.assay_result_total ||
          (dataset.assay_censored_results?.length ?? 0) < dataset.assay_censored_total,
        samplesTruncated: dataset.samples.length < dataset.sample_total,
      }
    : NO_OVERLAY;

  return {
    data: dataset ?? null,
    availableVariables: pair?.manifest.variables ?? [],
    availableExclusions: pair?.manifest.eligibility_exclusions ?? [],
    availableAssayExclusions: pair?.manifest.assay_eligibility_exclusions ?? [],
    availableAssays,
    overlay,
    loading: dataset === undefined && error === null,
    refreshing: (query.isFetching || manifest.isFetching) && dataset !== undefined,
    error:
      error instanceof Error
        ? error.message
        : query.isError || manifest.isError
          ? 'Failed to load run data'
          : null,
    reload: () => {
      void query.refetch();
      void manifest.refetch();
    },
  };
}
