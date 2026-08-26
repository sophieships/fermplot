'use client';

import { IconUpload } from '@tabler/icons-react';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { TablePagination } from '@/components/table-pagination';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { type RunsListParams, runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import { MAX_COMPARISON_RUNS, type RunFacets, type RunSummary } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { FilterChipBar } from './components/filter-chip-bar';
import { RunsEmptyState } from './components/runs-empty-state';
import { RunsSkeleton, RunsTableSkeleton } from './components/runs-skeleton';
import { RunsToolbar } from './components/runs-toolbar';
import { SelectionToolbar } from './components/selection-toolbar';
import { useExperimentNames } from './hooks/use-experiment-names';
import { useRunsFilters } from './hooks/use-runs-filters';
import { useRunsSelection } from './hooks/use-runs-selection';
import { exportRuns } from './lib/export';
import { ARCHIVE_DENIED, runWriteErrorMessage } from './lib/run-write';
import { permitsWorkspaceWrite } from './lib/workspace-role';
import { RunsViewErrorBoundary } from './runs-view-error-boundary';
import type { GroupingOption, RunView } from './types';

// The table is the heaviest thing on this route; the boundary keeps it off every other
// one, and the skeleton is what /runs shows until it arrives.
const RunsTable = dynamic(() => import('./components/runs-table').then((m) => m.RunsTable), {
  ssr: false,
  loading: () => <RunsTableSkeleton />,
});

const RUNS_PAGE_SIZE = 50;

/** How many run names the archive dialog and its summary toast spell out before counting. */
const ARCHIVE_NAMES_SHOWN = 10;

/** A capped, human-readable list of run names — a 50-run failure must not fill the screen. */
function nameList(names: readonly string[]): string {
  const shown = names.slice(0, ARCHIVE_NAMES_SHOWN);
  const overflow = names.length - shown.length;
  return overflow > 0 ? `${shown.join(', ')} and ${overflow} more` : shown.join(', ');
}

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
    durationHours: summary.duration_hours ?? undefined,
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
  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [groupBy, setGroupBy] = useState<GroupingOption>('none');
  const requestControllerRef = useRef<AbortController | null>(null);

  // The page lives in the URL beside the filters, so a page is shareable and the back
  // button walks back through it (#538).
  const {
    filters,
    page,
    setPage,
    correctPage,
    sort,
    setSort,
    debouncedSearch,
    updateFilters,
    clearFilters,
    hasActiveFilters,
  } = useRunsFilters();
  const offset = (page - 1) * RUNS_PAGE_SIZE;
  const scaleL = Number(filters.scaleL);

  const discoveryParams = useMemo<RunsListParams>(
    () => ({
      limit: RUNS_PAGE_SIZE,
      offset,
      ...(debouncedSearch.trim() ? { search: debouncedSearch.trim() } : {}),
      ...(filters.status.length > 0 ? { status: filters.status } : {}),
      ...(filters.startedAfter ? { started_after: filters.startedAfter } : {}),
      ...(filters.startedBefore ? { started_before: filters.startedBefore } : {}),
      ...(filters.program ? { program: filters.program } : {}),
      ...(filters.site ? { site: filters.site } : {}),
      // The facet reports the discrete scales the corpus holds; the list endpoint filters
      // by range, so one bucket is a range of itself.
      ...(Number.isFinite(scaleL) && scaleL > 0
        ? { scale_l_min: scaleL, scale_l_max: scaleL }
        : {}),
      ...(filters.modelKey ? { model_key: filters.modelKey } : {}),
      ...(filters.anomalyProfile ? { anomaly_profile: filters.anomalyProfile } : {}),
      ...(filters.tag.trim() ? { tag: [filters.tag.trim()] } : {}),
      ...(filters.organism ? { organism: filters.organism } : {}),
      ...(filters.product ? { product: filters.product } : {}),
      ...(filters.campaign ? { campaign: filters.campaign } : {}),
      ...(filters.experimentId ? { experiment_id: filters.experimentId } : {}),
      // Absent unless the reader chose an order, so the server's newest-first default is
      // the one thing an unsorted list can be.
      ...(sort ? { sort: sort.field, order: sort.order } : {}),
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
    const controller = new AbortController();
    requestControllerRef.current = controller;
    try {
      setLoading(true);
      setError(null);
      const facetParams = { ...discoveryParams };
      delete facetParams.limit;
      delete facetParams.offset;
      // Facets are counts; ordering them by a run column would be meaningless and the
      // route does not take the params at all.
      delete facetParams.sort;
      delete facetParams.order;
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
        // Nobody asked for this move -- the URL points past the end of the result set, so
        // the list corrects itself onto the last real page. `correctPage`, not `setPage`:
        // a pushed entry here would send Back to the unusable page, which corrects again.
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
      const message = err instanceof Error ? err.message : 'Failed to load runs';
      setError(message);
    } finally {
      if (requestControllerRef.current === controller) {
        requestControllerRef.current = null;
        if (!controller.signal.aborted) setLoading(false);
      }
    }
  }, [correctPage, discoveryParams, offset]);

  useEffect(() => {
    void loadData();
    return () => requestControllerRef.current?.abort();
  }, [loadData]);

  const router = useRouter();
  const {
    selectedRunIds,
    selectedRuns,
    updateSelection,
    clearSelection,
    retainSelection,
    selectionCount,
  } = useRunsSelection(runs);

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

  const { principal } = useCurrentUser();
  // Advisory only — see `permitsWorkspaceWrite`. With enforcement off this permits
  // everyone, which is correct: the server checks nothing then, so a client block would
  // deny a write the API accepts. When enforcement is on, a 403 the gate misses still
  // reaches the summary toast below.
  const canArchive = permitsWorkspaceWrite(principal?.active_workspace?.role, 'admin');
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [archiving, setArchiving] = useState(false);

  const archiveSelected = useCallback(async () => {
    setArchiving(true);
    // Sequential, not Promise.all: the route is rate limited at WRITE_LIMIT (30/minute,
    // `backend/app/core/rate_limit.py:41`), so a parallel burst over a large selection
    // turns into 429s. The failures are collected instead of thrown so one rejection
    // cannot hide the runs that did archive.
    const failed: { id: string; name: string; reason: string }[] = [];
    for (const run of selectedRuns) {
      try {
        await runsAPI.archive(run.id);
      } catch (error) {
        logError(error, { runId: run.id, operation: 'archiveRuns' });
        failed.push({
          id: run.id,
          name: run.name,
          reason: runWriteErrorMessage(error, ARCHIVE_DENIED),
        });
      }
    }
    setArchiving(false);
    setArchiveOpen(false);
    const archived = selectedRuns.length - failed.length;
    if (failed.length > 0) {
      // Grouped by reason, not attributed to the first one: a sequential bulk loop mixes
      // causes routinely — a 429 from the write limiter, then 403s — and naming one cause
      // over ten runs would state confidently something true of only the first. A bare
      // name list said nothing, which was less wrong than saying the wrong thing.
      const byReason = new Map<string, string[]>();
      for (const { name, reason } of failed) {
        const names = byReason.get(reason);
        if (names) names.push(name);
        else byReason.set(reason, [name]);
      }
      const clauses = [...byReason].map(([reason, names]) => `${reason} (${nameList(names)})`);
      toast.error(`Archived ${archived} of ${selectedRuns.length} runs. ${clauses.join(' ')}`);
    } else {
      toast.success(`Archived ${archived} ${archived === 1 ? 'run' : 'runs'}.`);
    }
    // The runs that archived leave the selection; the ones that failed stay in it, so the
    // user can retry them without hunting them down again. (Re-archiving is free anyway —
    // the route is idempotent, `runs.py:1285-1288` — so the risk is the lost retry path,
    // not a double write.)
    //
    // `retainSelection`, not `updateSelection`: the latter is told the selection for the
    // *current page*, so on a cross-page selection it would keep archived rows that happen
    // to be off-page and drop failed ones that are.
    retainSelection(new Set(failed.map(({ id }) => id)));
    await loadData();
  }, [loadData, retainSelection, selectedRuns]);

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
    // A column that owns the height the shell gives it: the table scrolls inside it and
    // the pagination sits under the table, on screen. It used to be an ordinary stacked
    // block over a table sized to `100vh - 220px`, a constant that knew nothing about the
    // filter bar above it -- so expanding "More filters" pushed Page 1 of 1 / Previous /
    // Next off the bottom of the window.
    <div className="flex min-h-0 flex-1 flex-col gap-4">
      <div className="shrink-0 space-y-3">
        <FilterChipBar
          filters={filters}
          onFiltersChange={updateFilters}
          onClearAll={clearFilters}
          facets={facets}
          experimentName={
            filters.experimentId ? experimentNames.get(filters.experimentId) : undefined
          }
        />
        <RunsToolbar
          searchQuery={filters.searchQuery}
          onSearchChange={(value) => updateFilters({ searchQuery: value })}
          groupBy={groupBy}
          onGroupByChange={setGroupBy}
          onExport={() => handleExport('csv')}
          showExport={selectionCount === 0}
          rangeStart={total === 0 ? 0 : offset + 1}
          rangeEnd={Math.min(offset + runs.length, total)}
          filteredTotal={total}
        />
      </div>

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
          onArchive={() => setArchiveOpen(true)}
          archiveDisabledReason={canArchive ? undefined : ARCHIVE_DENIED}
        />
      )}

      <Dialog open={archiveOpen} onOpenChange={setArchiveOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              Archive {selectionCount} {selectionCount === 1 ? 'run' : 'runs'}?
            </DialogTitle>
            <DialogDescription>
              These runs leave the list. Nothing is deleted — filter by the archived status to find
              them again and restore them.
            </DialogDescription>
          </DialogHeader>
          <ul className="max-h-48 list-disc overflow-y-auto pl-5 text-sm">
            {selectedRuns.slice(0, ARCHIVE_NAMES_SHOWN).map((run) => (
              <li key={run.id} className="[overflow-wrap:anywhere]">
                {run.name}
              </li>
            ))}
            {selectedRuns.length > ARCHIVE_NAMES_SHOWN && (
              <li className="list-none text-muted-foreground">
                and {selectedRuns.length - ARCHIVE_NAMES_SHOWN} more
              </li>
            )}
          </ul>
          <DialogFooter>
            <Button variant="outline" onClick={() => setArchiveOpen(false)} disabled={archiving}>
              Cancel
            </Button>
            <Button variant="destructive" onClick={archiveSelected} disabled={archiving}>
              Archive runs
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {runs.length === 0 ? (
        <RunsEmptyState hasFilters={hasActiveFilters} onClearFilters={clearFilters} />
      ) : (
        <>
          {/* min-h-0 is what lets the grid shrink: without it the flex item's automatic
              minimum is its content height and the column overflows instead of scrolling. */}
          <div className="min-h-0 flex-1">
            <RunsTable
              runs={runs}
              loading={loading}
              onRowClick={() => {}}
              selectedRunIds={selectedRunIds}
              onSelectionChange={updateSelection}
              groupBy={groupBy}
              density={density}
              experimentNames={experimentNames}
              sort={sort}
              onSortChange={setSort}
            />
          </div>
          <div className="shrink-0">
            {/* The shared control speaks offsets, because that is what the list
                endpoints take; this view keeps its page in the URL and converts here. */}
            <TablePagination
              offset={offset}
              limit={RUNS_PAGE_SIZE}
              total={total}
              onOffsetChange={(nextOffset) => setPage(Math.floor(nextOffset / RUNS_PAGE_SIZE) + 1)}
              label="Run library pages"
            />
          </div>
        </>
      )}
    </div>
  );
}

export default function RunsView() {
  return (
    <PageContainer fill>
      {/* Runs are created by upload -- there is no "new run" anywhere in the product --
          so the one cta this screen is allowed is the way to bring data in. */}
      <PageHeader
        className="mb-4 shrink-0"
        title="Runs"
        description="Every bioprocess run this workspace holds."
        actions={
          <Button variant="cta" asChild>
            <Link href="/upload">
              <IconUpload className="h-4 w-4" />
              Upload
            </Link>
          </Button>
        }
      />
      <RunsViewErrorBoundary>
        <Suspense fallback={<RunsSkeleton />}>
          <RunsViewContent />
        </Suspense>
      </RunsViewErrorBoundary>
    </PageContainer>
  );
}
