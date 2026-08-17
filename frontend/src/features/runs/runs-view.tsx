'use client';

import dynamic from 'next/dynamic';
import { useRouter } from 'next/navigation';
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { type RunsListParams, runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import { MAX_COMPARISON_RUNS, type RunFacets, type RunSummary } from '@/lib/validation/runs.schema';
import { RunsEmptyState } from './components/runs-empty-state';
import { RunsFilters } from './components/runs-filters';
import { RunsPagination } from './components/runs-pagination';
import { RunsSkeleton, RunsTableSkeleton } from './components/runs-skeleton';
import { SelectionToolbar } from './components/selection-toolbar';
import { useExperimentNames } from './hooks/use-experiment-names';
import { useRunsFilters } from './hooks/use-runs-filters';
import { useRunsSelection } from './hooks/use-runs-selection';
import { exportRuns } from './lib/export';
import { RunsViewErrorBoundary } from './runs-view-error-boundary';
import type { GroupingOption, RunsFilterState, RunView } from './types';

// ag-grid was 253 kB of the /runs first load until this went dynamic.
const RunsTable = dynamic(() => import('./components/runs-table').then((m) => m.RunsTable), {
  ssr: false,
  loading: () => <RunsTableSkeleton />,
});

const RUNS_PAGE_SIZE = 50;

function parseDateOrUndefined(dateStr: string | null | undefined): Date | undefined {
  if (!dateStr) return undefined;
  const d = new Date(dateStr);
  return Number.isNaN(d.getTime()) ? undefined : d;
}

export function toRunView(summary: RunSummary): RunView {
  return {
    id: summary.id,
    name: summary.name,
    status: summary.status,
    timezone: summary.timezone ?? undefined,
    startTime: parseDateOrUndefined(summary.run_start_ts_utc),
    endTime: parseDateOrUndefined(summary.run_end_ts_utc),
    createdAt: parseDateOrUndefined(summary.created_at),
    experimentId: summary.experiment_id ?? undefined,
    program: summary.program ?? undefined,
    site: summary.site ?? undefined,
    scaleL: summary.scale_l ?? undefined,
    organism: summary.organism ?? undefined,
    product: summary.product ?? undefined,
    modelKey: summary.model_key ?? undefined,
    operationMode: summary.operation_mode ?? undefined,
    anomalyProfile: summary.anomaly_profile ?? undefined,
    campaign: summary.campaign ?? undefined,
    seed: summary.seed ?? undefined,
    tags: summary.tags ?? [],
  };
}

function getDensityFromStorage(): 'comfortable' | 'compact' {
  if (typeof window === 'undefined') return 'comfortable';
  try {
    const value = localStorage.getItem('runs_density');
    return value === 'comfortable' || value === 'compact' ? value : 'comfortable';
  } catch (e) {
    logError(e);
    return 'comfortable';
  }
}

function RunsViewContent() {
  const [runs, setRuns] = useState<RunView[]>([]);
  const [facets, setFacets] = useState<RunFacets>();
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [groupBy, setGroupBy] = useState<GroupingOption>('none');
  const requestControllerRef = useRef<AbortController | null>(null);

  const { filters, debouncedSearch, updateFilters, clearFilters, hasActiveFilters } =
    useRunsFilters();

  const discoveryParams = useMemo<RunsListParams>(
    () => ({
      limit: RUNS_PAGE_SIZE,
      offset,
      ...(debouncedSearch.trim() ? { search: debouncedSearch.trim() } : {}),
      ...(filters.status !== 'all' ? { status: filters.status } : {}),
      ...(filters.program ? { program: filters.program } : {}),
      ...(filters.site ? { site: filters.site } : {}),
      ...(filters.modelKey ? { model_key: filters.modelKey } : {}),
      ...(filters.anomalyProfile ? { anomaly_profile: filters.anomalyProfile } : {}),
      ...(filters.tag.trim() ? { tag: [filters.tag.trim()] } : {}),
      ...(filters.organism ? { organism: filters.organism } : {}),
      ...(filters.product ? { product: filters.product } : {}),
      ...(filters.campaign ? { campaign: filters.campaign } : {}),
      ...(filters.experimentId ? { experiment_id: filters.experimentId } : {}),
    }),
    [
      debouncedSearch,
      filters.anomalyProfile,
      filters.campaign,
      filters.experimentId,
      filters.modelKey,
      filters.organism,
      filters.product,
      filters.program,
      filters.site,
      filters.status,
      filters.tag,
      offset,
    ]
  );

  const loadData = useCallback(async () => {
    requestControllerRef.current?.abort();
    const controller = new AbortController();
    requestControllerRef.current = controller;
    try {
      setLoading(true);
      setError(null);
      const facetParams = { ...discoveryParams };
      delete facetParams.limit;
      delete facetParams.offset;
      const [response, facetResponse] = await Promise.all([
        runsAPI.list(discoveryParams, { signal: controller.signal }),
        runsAPI.facets(facetParams, { signal: controller.signal }).catch((facetError) => {
          if (!controller.signal.aborted) {
            logError(facetError, { context: 'RunsView.loadFacets' });
          }
          return null;
        }),
      ]);
      if (controller.signal.aborted) return;
      if (response.total > 0 && offset >= response.total) {
        setOffset(Math.floor((response.total - 1) / RUNS_PAGE_SIZE) * RUNS_PAGE_SIZE);
        return;
      }
      setRuns(response.runs.map(toRunView));
      setTotal(response.total);
      if (facetResponse) setFacets(facetResponse.facets);
      setHasLoaded(true);
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err);
      const message = err instanceof Error ? err.message : 'Failed to load runs';
      setError(message);
    } finally {
      if (requestControllerRef.current === controller) {
        requestControllerRef.current = null;
        if (!controller.signal.aborted) setLoading(false);
      }
    }
  }, [discoveryParams, offset]);

  useEffect(() => {
    void loadData();
    return () => requestControllerRef.current?.abort();
  }, [loadData]);

  const handleFiltersChange = useCallback(
    (nextFilters: Partial<RunsFilterState>) => {
      setOffset(0);
      updateFilters(nextFilters);
    },
    [updateFilters]
  );

  const router = useRouter();
  const { selectedRunIds, selectedRuns, updateSelection, clearSelection, selectionCount } =
    useRunsSelection(runs);

  const handleCompare = useCallback(() => {
    const params = new URLSearchParams();
    params.set('runs', [...selectedRunIds].join(','));
    router.push(`/analytics/compare?${params.toString()}`);
  }, [selectedRunIds, router]);

  const handleExport = async (format: 'csv' | 'json') => {
    const runsToExport = selectionCount > 0 ? selectedRuns : runs;
    try {
      await exportRuns(runsToExport, { format });
    } catch (err) {
      logError(err);
    }
  };

  const [density] = useState<'comfortable' | 'compact'>(getDensityFromStorage);

  // Only fetched where a name would actually be shown, so the common case — an unfiltered,
  // ungrouped list — costs no extra request.
  const experimentNames = useExperimentNames(
    Boolean(filters.experimentId) || groupBy === 'experiment'
  );

  if (loading && !hasLoaded) {
    return <RunsSkeleton />;
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <p className="text-destructive mb-4">Error loading runs: {error}</p>
        <Button variant="outline" onClick={loadData}>
          Retry
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <RunsFilters
        filters={filters}
        onFiltersChange={handleFiltersChange}
        groupBy={groupBy}
        onGroupByChange={setGroupBy}
        facets={facets}
        rangeStart={total === 0 ? 0 : offset + 1}
        rangeEnd={Math.min(offset + runs.length, total)}
        filteredTotal={total}
        onExport={() => handleExport('csv')}
        showExport={selectionCount === 0}
        experimentName={
          filters.experimentId ? experimentNames.get(filters.experimentId) : undefined
        }
      />

      {selectionCount > 0 && (
        <SelectionToolbar
          selectedCount={selectionCount}
          onClearSelection={clearSelection}
          onExport={handleExport}
          onCompare={handleCompare}
          compareDisabledReason={
            selectionCount > MAX_COMPARISON_RUNS
              ? `Select no more than ${MAX_COMPARISON_RUNS} runs to compare`
              : undefined
          }
        />
      )}

      {runs.length === 0 ? (
        <RunsEmptyState
          hasFilters={hasActiveFilters}
          onClearFilters={() => {
            setOffset(0);
            clearFilters();
          }}
        />
      ) : (
        <>
          <RunsTable
            runs={runs}
            loading={loading}
            onRowClick={() => {}}
            selectedRunIds={selectedRunIds}
            onSelectionChange={updateSelection}
            groupBy={groupBy}
            density={density}
            experimentNames={experimentNames}
          />
          <RunsPagination
            offset={offset}
            limit={RUNS_PAGE_SIZE}
            total={total}
            onOffsetChange={setOffset}
          />
        </>
      )}
    </div>
  );
}

export default function RunsView() {
  return (
    <div className="px-4 lg:px-6 2xl:px-8 py-4">
      <RunsViewErrorBoundary>
        <Suspense fallback={<RunsSkeleton />}>
          <RunsViewContent />
        </Suspense>
      </RunsViewErrorBoundary>
    </div>
  );
}
