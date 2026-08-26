'use client';

import { IconUpload } from '@tabler/icons-react';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { type RunsListParams, runsAPI } from '@/lib/api/endpoints/runs';
import { switchableDemoWorkspace } from '@/lib/demo-workspace';
import { logError } from '@/lib/error-utils';
import { MAX_COMPARISON_RUNS, type RunFacets, type RunSummary } from '@/lib/validation/runs.schema';
import { useContainerWidth } from '@/hooks/use-container-width';
import { useIsMobile } from '@/hooks/use-mobile';
import { useCurrentUser } from '@/providers/auth-provider';
import { ARCHIVE_NAMES_SHOWN, ArchiveRunsDialog } from './components/archive-runs-dialog';
import { FilterChipBar } from './components/filter-chip-bar';
import { RunsNoMatches } from './components/runs-empty-state';
import { RunsOnboarding } from './components/runs-onboarding';
import { RunsSkeleton, RunsTableSkeleton } from './components/runs-skeleton';
import { RunsTableFooter } from './components/runs-table-footer';
import { RunsToolbar } from './components/runs-toolbar';
import { SelectionToolbar } from './components/selection-toolbar';
import { AddColumnPicker } from './components/add-column-picker';
import { useExperimentNames } from './hooks/use-experiment-names';
import { useMeasuredColumnWidths } from './hooks/use-measured-column-widths';
import { useMetricsCatalog } from './hooks/use-metrics-catalog';
import { useRunsSummary } from './hooks/use-runs-summary';
import { useUnitSymbols } from './hooks/use-unit-symbols';
import { useRunsFilters } from './hooks/use-runs-filters';
import { useRunsSelection } from './hooks/use-runs-selection';
import { exportRuns } from './lib/export';
import { isNarrowContainer } from './lib/narrow-container';
import { DEFAULT_RUNS_SORT } from './lib/run-sort';
import { MAX_SUMMARY_COLUMNS } from '@/lib/validation/runs.schema';
import { type MetricColumn, metricColumnKey } from './lib/metric-columns';
import { buildSummaryColumns } from './lib/summary-columns';
import { ARCHIVE_DENIED, runWriteErrorMessage } from './lib/run-write';
import { permitsWorkspaceWrite } from './lib/workspace-role';
import { RunsViewErrorBoundary } from './runs-view-error-boundary';
import type { GroupingOption, RunsDensity, RunView } from './types';

// The table is the heaviest thing on this route; the boundary keeps it off every other
// one, and the skeleton is what /runs shows until it arrives.
const RunsTable = dynamic(() => import('./components/runs-table').then((m) => m.RunsTable), {
  ssr: false,
  loading: () => <RunsTableSkeleton />,
});

const RUNS_PAGE_SIZE = 50;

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

/** Where a reader's density choice lives between visits. Per browser, not per workspace. */
const DENSITY_STORAGE_KEY = 'runs_density';

function getDensityFromStorage(): RunsDensity {
  if (typeof window === 'undefined') return 'comfortable';
  try {
    const value = localStorage.getItem(DENSITY_STORAGE_KEY);
    return value === 'comfortable' || value === 'compact' ? value : 'comfortable';
  } catch (e) {
    logError(e);
    return 'comfortable';
  }
}

function storeDensity(density: RunsDensity): void {
  try {
    localStorage.setItem(DENSITY_STORAGE_KEY, density);
  } catch (e) {
    // A blocked or full localStorage is not a reason to refuse the choice for this visit.
    logError(e);
  }
}

function RunsViewContent() {
  const [runs, setRuns] = useState<RunView[]>([]);
  const [facets, setFacets] = useState<RunFacets>();
  const [total, setTotal] = useState(0);
  // The unfiltered count, for the fact row and the footer. Read once per mount rather than
  // per keystroke: the number the workspace holds does not move while a filter is typed.
  const [workspaceTotal, setWorkspaceTotal] = useState<number>();
  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [groupBy, setGroupBy] = useState<GroupingOption>('none');
  const requestControllerRef = useRef<AbortController | null>(null);

  // The page lives in the URL beside the filters, so a page is shareable and the back
  // button walks back through it (#538).
  const {
    filters,
    metricColumns,
    setMetricColumns,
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
      // Always sent, even when the URL names no order. The header paints Started
      // descending as the list's default (`DEFAULT_RUNS_SORT`), and the server's own
      // default is `created_at` -- so leaving it off made the header state an order the
      // rows were not in. The URL still says only what was chosen.
      sort: (sort ?? DEFAULT_RUNS_SORT).field,
      order: (sort ?? DEFAULT_RUNS_SORT).order,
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

  // One unfiltered head request, for the two places the list has to say how much of the
  // workspace it is showing. `limit: 1` because only `total` is read.
  useEffect(() => {
    const controller = new AbortController();
    runsAPI
      .list({ limit: 1 }, { signal: controller.signal })
      .then((response) => setWorkspaceTotal(response.total))
      .catch((error) => {
        if (!controller.signal.aborted) logError(error, { context: 'RunsView.workspaceTotal' });
      });
    return () => controller.abort();
  }, []);

  const router = useRouter();
  const {
    selectedRunIds,
    selectedRuns,
    updateSelection,
    clearSelection,
    retainSelection,
    selectionCount,
  } = useRunsSelection(runs);

  const openCompare = useCallback(
    (runIds: readonly string[]) => {
      const params = new URLSearchParams();
      params.set('runs', runIds.join(','));
      router.push(`/analytics/compare?${params.toString()}`);
    },
    [router]
  );

  const handleCompare = useCallback(
    () => openCompare([...selectedRunIds]),
    [openCompare, selectedRunIds]
  );

  // CSV only: the design's selection bar has four actions and JSON is not one of them, so
  // nothing on this screen renders the other branch. `exportRuns` still takes a format --
  // it is library code with its own tests, and deleting a capability nobody asked me to
  // delete is not this PR's job.
  const handleExport = async () => {
    const runsToExport = selectionCount > 0 ? selectedRuns : runs;
    try {
      await exportRuns(runsToExport, { format: 'csv' });
    } catch (err) {
      logError(err);
    }
  };

  const { isSwitching, principal, selectWorkspace } = useCurrentUser();
  // Advisory only — see `permitsWorkspaceWrite`. With enforcement off this permits
  // everyone, which is correct: the server checks nothing then, so a client block would
  // deny a write the API accepts. When enforcement is on, a 403 the gate misses still
  // reaches the summary toast below.
  const canArchive = permitsWorkspaceWrite(principal?.active_workspace?.role, 'admin');
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [archiving, setArchiving] = useState(false);

  const archiveSelected = useCallback(
    async (reason: string) => {
      setArchiving(true);
      // Sequential, not Promise.all: the route is rate limited at WRITE_LIMIT (30/minute,
      // `backend/app/core/rate_limit.py:41`), so a parallel burst over a large selection
      // turns into 429s. The failures are collected instead of thrown so one rejection
      // cannot hide the runs that did archive.
      const failed: { id: string; name: string; reason: string }[] = [];
      for (const run of selectedRuns) {
        try {
          await runsAPI.archive(run.id, reason);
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
        // over ten runs would state confidently something true of only the first.
        const byReason = new Map<string, string[]>();
        for (const failure of failed) {
          const names = byReason.get(failure.reason);
          if (names) names.push(failure.name);
          else byReason.set(failure.reason, [failure.name]);
        }
        const clauses = [...byReason].map(
          ([failureReason, names]) => `${failureReason} (${nameList(names)})`
        );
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
      retainSelection(new Set(failed.map((failure) => failure.id)));
      await loadData();
    },
    [loadData, retainSelection, selectedRuns]
  );

  const [density, setDensityState] = useState<RunsDensity>(getDensityFromStorage);
  const setDensity = useCallback((next: RunsDensity) => {
    setDensityState(next);
    storeDensity(next);
  }, []);

  // Only fetched where a name would actually be shown, so the common case — an unfiltered,
  // ungrouped list — costs no extra request.
  const experimentNames = useExperimentNames(
    Boolean(filters.experimentId) || groupBy === 'experiment'
  );

  const removeMetricColumn = useCallback(
    (column: MetricColumn) => {
      const key = metricColumnKey(column);
      setMetricColumns(metricColumns.filter((existing) => metricColumnKey(existing) !== key));
    },
    [metricColumns, setMetricColumns]
  );

  // One summary call per page, behind the list rather than in front of it: the rows are
  // readable as soon as `GET /runs` answers, and the measurement scans fill in after.
  const runIds = useMemo(() => runs.map((run) => run.id), [runs]);
  const summary = useRunsSummary(runIds, metricColumns);
  // Widths are measured only once the fonts are in, and again whenever they change; the
  // generation is what makes the column model rebuild when they do.
  const fontGeneration = useMeasuredColumnWidths();
  const summaryColumns = useMemo(
    () =>
      buildSummaryColumns({
        summary: summary.response,
        byRun: summary.byRun,
        loading: summary.loading,
        metricColumns,
        onRemoveColumn: removeMetricColumn,
        measureWidths: fontGeneration > 0,
      }),
    [
      fontGeneration,
      metricColumns,
      removeMetricColumn,
      summary.byRun,
      summary.loading,
      summary.response,
    ]
  );

  // The selection bar floats over the content column where the column has room for it
  // beside the footer's two halves, and docks under the table where it does not. Asked of
  // the column itself, for the same reason the table asks its scrollport.
  const columnRef = useRef<HTMLDivElement>(null);
  const columnWidth = useContainerWidth(columnRef);
  const viewportNarrow = useIsMobile();
  const narrowColumn = isNarrowContainer(columnWidth, viewportNarrow);

  // The picker offers the whole metrics reference: a column can name a metric no run on
  // *this page* carries, and those cells honestly read as an em dash.
  const catalog = useMetricsCatalog();
  const unitSymbols = useUnitSymbols();
  const pickerMetrics = useMemo(
    () =>
      (catalog.data ?? [])
        .filter((metric) => metric.is_active)
        .map((metric) => ({
          code: metric.code,
          name: metric.display_name,
          unit: metric.default_unit_id ? (unitSymbols.get(metric.default_unit_id) ?? null) : null,
          category: metric.measurement_category ?? null,
        })),
    [catalog.data, unitSymbols]
  );

  // Stable, because the table memoises its column model on it: a fresh closure each
  // render would rebuild ten columns and hand `useTable` a new array every time.
  const compareOneRun = useCallback((run: RunView) => openCompare([run.id]), [openCompare]);

  /**
   * On for a column the table does not have, off for one it does.
   *
   * A picker that could only add left a reader who added the wrong column with no way out
   * of it: re-picking was a no-op and localStorage restored the set on the next bare
   * `/runs` (#570).
   */
  const toggleMetricColumn = useCallback(
    (column: MetricColumn) => {
      const key = metricColumnKey(column);
      if (metricColumns.some((existing) => metricColumnKey(existing) === key)) {
        removeMetricColumn(column);
        return;
      }
      setMetricColumns([...metricColumns, column].slice(0, MAX_SUMMARY_COLUMNS));
    },
    [metricColumns, removeMetricColumn, setMetricColumns]
  );

  // The first load, before there is anything to show. The header still renders: the route
  // knows its own name, and a title that appears a beat after the page did is a page that
  // looks broken.
  const firstLoad = loading && !hasLoaded;

  // No runs at all, and nothing filtering them out: an onboarding problem, not a search
  // one. The table, the filters and the density control are all absent — there is nothing
  // to filter — and the page's single `--cta` moves into the empty state.
  const onboarding = hasLoaded && total === 0 && !hasActiveFilters && workspaceTotal === 0;

  // The product's demo is the seeded Demo Lab workspace, which approval can admit someone
  // to alongside their own (`grant_demo_workspace`, `backend/app/services/access_requests.py`).
  // There is no demo *route*: a link that filtered this workspace was pointing at the same
  // empty list the reader is already looking at.
  const demoWorkspace = switchableDemoWorkspace(principal);

  return (
    // A column that owns the height the shell gives it: the table scrolls inside it and
    // the footer sits under the table, on screen.
    //
    // `relative`, because the selection bar pins to this content column rather than to
    // the viewport -- a fixed overlay would sit over the sidebar and over any dialog.
    <div ref={columnRef} className="relative flex min-h-0 flex-1 flex-col gap-4">
      <PageHeader
        className="shrink-0"
        title="Runs"
        titleProps={{ className: 'text-[1.875rem] leading-[1.1] tracking-[-0.015em]' }}
        actions={
          onboarding ? (
            // The onboarding state's one orange action lives in the empty state, so the
            // header must not offer a second — a screen gets one `--cta`. And nothing at
            // all for a reader with no demo membership: an action that leads nowhere is
            // worse than the space it fills.
            demoWorkspace ? (
              <Button
                variant="secondary"
                disabled={isSwitching}
                onClick={() => {
                  // The same switch the profile menu makes (`components/nav-user.tsx`),
                  // which lands on /runs by itself: `activatePrincipal` navigates to the
                  // workspace-safe href for the current route before it swaps the scope.
                  void selectWorkspace(demoWorkspace.id).catch(() => {
                    toast.error(`Could not open ${demoWorkspace.name}. Try again.`);
                  });
                }}
              >
                See a demo run
              </Button>
            ) : null
          ) : (
            // Runs are created by upload -- there is no "new run" anywhere in the product
            // -- so the one cta this screen is allowed is the way to bring data in.
            <Button variant="cta" asChild>
              <Link href="/upload">
                <IconUpload aria-hidden="true" className="size-4" />
                Upload
              </Link>
            </Button>
          )
        }
      >
        <p className="text-muted-foreground mt-[7px] flex flex-wrap items-baseline gap-x-2 text-xs">
          {firstLoad && workspaceTotal === undefined ? (
            // A count nobody has yet is worse than no count: "0 runs in this workspace"
            // would be wrong for a beat on every load.
            <span className="bg-muted block h-3 w-40 rounded" aria-hidden="true" />
          ) : onboarding ? (
            <span>No runs yet in this workspace</span>
          ) : (
            <>
              <span>
                <span className="font-mono tabular-nums">
                  {(workspaceTotal ?? total).toLocaleString('en-GB')}
                </span>{' '}
                runs in this workspace
              </span>
              {hasActiveFilters ? (
                <>
                  <span aria-hidden="true" className="text-muted-foreground/55">
                    ·
                  </span>
                  <span>
                    <span className="font-mono tabular-nums">
                      {total.toLocaleString('en-GB')}
                    </span>{' '}
                    match these filters
                  </span>
                </>
              ) : null}
            </>
          )}
        </p>
      </PageHeader>

      {/* A failed reload keeps the rows it already had: throwing away a readable list
          because the *next* request failed loses the reader more than the banner tells
          them. Only a first load with nothing to keep gets the bare error. */}
      {error ? (
        <Alert variant="error" className="flex shrink-0 items-center gap-3">
          <AlertDescription className="flex-1">
            {hasLoaded ? `Could not refresh the list: ${error}` : `Could not load runs: ${error}`}
          </AlertDescription>
          <Button variant="outline" size="sm" onClick={loadData}>
            Retry
          </Button>
        </Alert>
      ) : null}

      {firstLoad ? (
        <RunsSkeleton />
      ) : onboarding ? (
        <RunsOnboarding />
      ) : (
        <>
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
              density={density}
              onDensityChange={setDensity}
              onExport={handleExport}
              showExport={selectionCount === 0}
              addColumn={
                <AddColumnPicker
                  metrics={pickerMetrics}
                  columns={metricColumns}
                  onToggle={toggleMetricColumn}
                />
              }
            />
          </div>

          <ArchiveRunsDialog
            open={archiveOpen}
            onOpenChange={setArchiveOpen}
            runs={selectedRuns}
            archiving={archiving}
            onConfirm={archiveSelected}
          />

          {/* min-h-0 is what lets the grid shrink: without it the flex item's automatic
              minimum is its content height and the column overflows instead of scrolling. */}
          <div className="min-h-0 flex-1">
            <RunsTable
              runs={runs}
              loading={loading}
              selectedRunIds={selectedRunIds}
              onSelectionChange={updateSelection}
              onCompareRun={compareOneRun}
              groupBy={groupBy}
              density={density}
              experimentNames={experimentNames}
              sort={sort}
              onSortChange={setSort}
              runColumns={summaryColumns.runColumns}
              metricColumns={summaryColumns.metricTableColumns}
              emptyBody={<RunsNoMatches onClearFilters={clearFilters} />}
              footer={
                <RunsTableFooter
                  rangeStart={total === 0 ? 0 : offset + 1}
                  rangeEnd={Math.min(offset + runs.length, total)}
                  filteredTotal={total}
                  workspaceTotal={workspaceTotal}
                  page={page}
                  pageCount={Math.max(Math.ceil(total / RUNS_PAGE_SIZE), 1)}
                  onPageChange={setPage}
                />
              }
            />
          </div>

          {/* After the table in the flow, so that docked it lands under the table and in
              the tab order after the rows it acts on. Floating, the order is only that. */}
          <SelectionToolbar
            selectedCount={selectionCount}
            compareLimit={MAX_COMPARISON_RUNS}
            docked={narrowColumn}
            onClearSelection={clearSelection}
            onExport={handleExport}
            onCompare={handleCompare}
            // Absent, not disabled, for everyone below admin: the reason a scientist
            // cannot archive is not something they can act on from this bar.
            onArchive={canArchive ? () => setArchiveOpen(true) : undefined}
          />
        </>
      )}
    </div>
  );
}

export default function RunsView() {
  return (
    <PageContainer fill>
      <RunsViewErrorBoundary>
        <Suspense fallback={<RunsSkeleton />}>
          <RunsViewContent />
        </Suspense>
      </RunsViewErrorBoundary>
    </PageContainer>
  );
}
