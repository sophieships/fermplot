import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useRef } from 'react';
import { z } from 'zod';
import {
  type RunAssayResult,
  type RunDataResponse,
  type RunDataVariable,
  type RunEligibilityExclusion,
  runsAPI,
} from '@/lib/api/endpoints/runs';
import type { SampleRead } from '@/lib/api/endpoints/samples';
import { isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';
import {
  DEFAULT_RUN_DATA_MAX_POINTS,
  type RunDataSelection,
  runDataQueryKey,
} from '@/lib/run-data-query';
import type { DataRevision } from '@/lib/validation/common.schema';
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
  error: Error | null;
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
  return [
    ...dataset.assay_results,
    ...dataset.assay_censored_results,
    ...(dataset.reported_assays ?? []),
  ];
}

export function overlayIsIncomplete(overlay: RunOverlayState): boolean {
  return overlay.resultsTruncated || overlay.samplesTruncated;
}

function completeMetricSet(full: RunDataResponse | undefined) {
  // Unplotted or truncated results can make two identical panel sets report different counts.
  if (
    !full ||
    full.quality_exclusions.length ||
    full.eligibility_exclusions.length ||
    full.assay_quality_exclusions.length ||
    full.assay_eligibility_exclusions.length ||
    full.assay_projection_count ||
    full.assay_results.length !== full.assay_result_total ||
    full.assay_censored_results.length !== full.assay_censored_total
  ) {
    return null;
  }
  const codes = new Set(full.variables.map((variable) => variable.variable_name));
  for (const assay of full.assay_results) codes.add(assay.metric_code);
  for (const assay of full.assay_censored_results) codes.add(assay.metric_code);
  return codes;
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
  const manifestSelection = { ...selection };
  delete manifestSelection.metrics;
  delete manifestSelection.start_hours;
  delete manifestSelection.end_hours;
  const manifest = useQuery({
    queryKey: runDataQueryKey(scopeKey, runId, manifestSelection),
    queryFn: ({ signal }) => queryFn(manifestSelection, signal),
    staleTime: Number.POSITIVE_INFINITY,
  });
  const allCodes = useMemo(() => completeMetricSet(manifest.data), [manifest.data]);
  const selected = selection.metrics;
  const useManifest =
    selection.start_hours === undefined &&
    selection.end_hours === undefined &&
    (!selected ||
      (allCodes !== null &&
        allCodes.size === new Set(selected).size &&
        selected.every((code) => allCodes.has(code))));
  const read = useManifest ? manifestSelection : selection;
  const query = useQuery({
    queryKey: runDataQueryKey(scopeKey, runId, read),
    queryFn: ({ signal }) => queryFn(read, signal),
    // A new revision or window must not blank a chart the reader is using.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === scopeKey && previous?.run_id === runId ? previous : undefined,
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
  const snapshot = pair?.manifest;
  const dataset = useMemo(() => {
    const read = pair?.dataset;
    return read?.reported_variables
      ? { ...read, variables: [...read.variables, ...read.reported_variables] }
      : read;
  }, [pair?.dataset]);
  const availableVariables = useMemo(
    () => [...(snapshot?.variables ?? []), ...(snapshot?.reported_variables ?? [])],
    [snapshot]
  );
  const error = query.error ?? manifest.error;
  const results = useMemo(() => (dataset ? plottedAssays(dataset) : []), [dataset]);
  const availableAssays = useMemo(() => (snapshot ? plottedAssays(snapshot) : []), [snapshot]);
  const overlay: RunOverlayState = dataset
    ? {
        ...NO_OVERLAY,
        results,
        samples: dataset.samples,
        resultTotal:
          dataset.assay_result_total +
          dataset.assay_censored_total +
          (dataset.reported_assay_total ?? 0),
        sampleTotal: dataset.sample_total,
        resultsTruncated:
          (dataset.reported_assays?.length ?? 0) < (dataset.reported_assay_total ?? 0) ||
          dataset.assay_results.length < dataset.assay_result_total ||
          dataset.assay_censored_results.length < dataset.assay_censored_total,
        samplesTruncated: dataset.samples.length < dataset.sample_total,
      }
    : NO_OVERLAY;

  return {
    data: dataset ?? null,
    availableVariables,
    availableExclusions: pair?.manifest.eligibility_exclusions ?? [],
    availableAssayExclusions: pair?.manifest.assay_eligibility_exclusions ?? [],
    availableAssays,
    overlay,
    loading: dataset === undefined && error === null,
    refreshing: (query.isFetching || manifest.isFetching) && dataset !== undefined,
    error,
    reload: () => {
      if (!useManifest) void query.refetch();
      void manifest.refetch();
    },
  };
}
