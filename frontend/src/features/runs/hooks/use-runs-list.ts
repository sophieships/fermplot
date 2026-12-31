import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  type RunFacets,
  type RunListItem,
  type RunsListParams,
  runsAPI,
} from '@/lib/api/endpoints/runs';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { DEFAULT_RUNS_SORT } from '@/lib/run-sort';
import type { RunView } from '@/lib/run-types';
import { toast } from '@/lib/toast';
import type { useRunsFilters } from './use-runs-filters';

export const RUNS_PAGE_SIZE = 50;

function parseDateOrUndefined(dateStr: string | null | undefined): Date | undefined {
  if (!dateStr) return undefined;
  const d = new Date(dateStr);
  return Number.isNaN(d.getTime()) ? undefined : d;
}

export function toRunView(summary: RunListItem): RunView {
  return {
    id: summary.id,
    name: summary.name,
    status: summary.status,
    timezone: summary.timezone ?? undefined,
    startTime: parseDateOrUndefined(summary.run_start_ts_utc),
    endTime: parseDateOrUndefined(summary.run_end_ts_utc),
    createdAt: parseDateOrUndefined(summary.created_at),
    experimentId: summary.experiment_id ?? undefined,
    experimentName: summary.experiment_name ?? undefined,
    strain: summary.strain ?? undefined,
    medium: summary.medium ?? undefined,
    program: summary.program ?? undefined,
    site: summary.site ?? undefined,
    scaleL: summary.scale_l ?? undefined,
    organism: summary.organism ?? undefined,
    product: summary.product ?? undefined,
    modelKey: summary.model_key ?? undefined,
    operationMode: summary.operation_mode ?? undefined,
    campaign: summary.campaign ?? undefined,
    seed: summary.seed ?? undefined,
    tags: summary.tags ?? [],
    durationHours: summary.duration_hours ?? undefined,
  };
}

export function useRunsList({
  filters,
  page,
  sort,
  debouncedSearch,
  correctPage,
}: ReturnType<typeof useRunsFilters>) {
  const [runs, setRuns] = useState<RunView[]>([]);
  const [facets, setFacets] = useState<RunFacets>();
  const [facetsError, setFacetsError] = useState<string | null>(null);
  const [total, setTotal] = useState(0);
  const [workspaceTotal, setWorkspaceTotal] = useState<number>();
  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestControllerRef = useRef<AbortController | null>(null);
  const offset = (page - 1) * RUNS_PAGE_SIZE;
  const scaleL = Number(filters.scaleL);
  const matchesNothing = filters.status.length === 0 && filters.undeclaredStatus.length > 0;

  const discoveryParams = useMemo<RunsListParams>(
    () => ({
      limit: RUNS_PAGE_SIZE,
      offset,
      ...(debouncedSearch.trim() ? { search: debouncedSearch.trim() } : {}),
      ...(filters.status.length > 0 ? { status: filters.status } : {}),
      ...(filters.startedAfter ? { started_after: filters.startedAfter } : {}),
      ...(filters.startedBefore ? { started_before: filters.startedBefore } : {}),
      ...(filters.strain.length ? { strain: filters.strain } : {}),
      ...(filters.medium.length ? { medium: filters.medium } : {}),
      ...(filters.strain.length && filters.medium.length
        ? { strain_medium_match: filters.strainMediumMatch }
        : {}),
      ...(filters.program ? { program: filters.program } : {}),
      ...(filters.site ? { site: filters.site } : {}),
      // The list endpoint filters by range; a facet bucket is sent as min == max.
      ...(Number.isFinite(scaleL) && scaleL > 0
        ? { scale_l_min: scaleL, scale_l_max: scaleL }
        : {}),
      ...(filters.modelKey ? { model_key: filters.modelKey } : {}),
      ...(filters.tag.trim() ? { tag: [filters.tag.trim()] } : {}),
      ...(filters.organism ? { organism: filters.organism } : {}),
      ...(filters.product ? { product: filters.product } : {}),
      ...(filters.seedSource ? { seed_source: filters.seedSource } : {}),
      ...(filters.campaign ? { campaign: filters.campaign } : {}),
      ...(filters.experimentId ? { experiment_id: filters.experimentId } : {}),
      ...(filters.flagged ? { flagged: true } : {}),
      // Always sent: the header paints `DEFAULT_RUNS_SORT` but the server's own default is
      // `created_at`, so leaving it off shows a header order the rows are not in.
      sort: (sort ?? DEFAULT_RUNS_SORT).field,
      order: (sort ?? DEFAULT_RUNS_SORT).order,
    }),
    [
      debouncedSearch,
      filters.strain,
      filters.medium,
      filters.strainMediumMatch,
      filters.campaign,
      filters.seedSource,
      filters.experimentId,
      filters.flagged,
      filters.modelKey,
      filters.organism,
      filters.product,
      filters.program,
      filters.site,
      filters.startedAfter,
      filters.startedBefore,
      filters.status,
      filters.tag,
      offset,
      scaleL,
      sort,
    ]
  );

  const loadData = useCallback(async () => {
    requestControllerRef.current?.abort();
    if (matchesNothing) {
      requestControllerRef.current = null;
      setRuns([]);
      setTotal(0);
      setError(null);
      setHasLoaded(true);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    requestControllerRef.current = controller;
    try {
      setLoading(true);
      setError(null);
      setFacetsError(null);
      const facetParams = { ...discoveryParams };
      delete facetParams.limit;
      delete facetParams.offset;
      // The facets route does not take sort params.
      delete facetParams.sort;
      delete facetParams.order;
      // Narrowing either picker by the other would hide choices for an OR query.
      delete facetParams.strain;
      delete facetParams.medium;
      delete facetParams.strain_medium_match;
      const [response, facetResponse] = await Promise.all([
        runsAPI.list(discoveryParams, { signal: controller.signal }),
        runsAPI.facets(facetParams, { signal: controller.signal }).catch((facetError) => {
          if (!controller.signal.aborted) {
            logError(facetError, { context: 'RunsView.loadFacets' });
            setFacetsError(getApiErrorMessage(facetError));
          }
          return null;
        }),
      ]);
      if (controller.signal.aborted) return;
      if (response.total > 0 && offset >= response.total) {
        // `correctPage`, not `setPage`: a pushed entry would send Back to the unusable page,
        // which corrects again.
        correctPage(Math.floor((response.total - 1) / RUNS_PAGE_SIZE) + 1);
        return;
      }
      setRuns(response.runs.map(toRunView));
      setTotal(response.total);
      if (facetResponse) setFacets(facetResponse.facets);
      setHasLoaded(true);
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err);
      setError(getApiErrorMessage(err));
    } finally {
      if (requestControllerRef.current === controller) {
        requestControllerRef.current = null;
        if (!controller.signal.aborted) setLoading(false);
      }
    }
  }, [correctPage, discoveryParams, matchesNothing, offset]);

  const reload = useCallback(() => {
    loadData().catch((failure: unknown) => setError(getApiErrorMessage(failure)));
  }, [loadData]);

  useEffect(() => {
    reload();
    return () => requestControllerRef.current?.abort();
  }, [reload]);

  useEffect(() => {
    const controller = new AbortController();
    runsAPI
      .list({ limit: 1 }, { signal: controller.signal })
      .then((response) => setWorkspaceTotal(response.total))
      .catch((error) => {
        if (controller.signal.aborted) return;
        logError(error, { context: 'RunsView.workspaceTotal' });
        // eslint-disable-next-line no-restricted-syntax -- a background count beside the list, not the list's own state.
        toast.error('The number of runs in this workspace could not be read.');
      });
    return () => controller.abort();
  }, []);

  return {
    runs,
    facets,
    facetsError,
    total,
    workspaceTotal,
    loading,
    hasLoaded,
    error,
    offset,
    discoveryParams,
    matchesNothing,
    loadData,
    reload,
  };
}
