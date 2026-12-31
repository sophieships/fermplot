import { IconUpload } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import { useCommandReplay } from '@/hooks/use-command-replay';
import { useUnitSymbols } from '@/hooks/use-unit-symbols';
import {
  type RunFacets,
  type RunSummary,
  type RunsListParams,
  runsAPI,
} from '@/lib/api/endpoints/runs';
import type { RequiredChangeReason } from '@/lib/change-reason';
import { countLabel } from '@/lib/count-label';
import { switchableDemoWorkspace } from '@/lib/demo-workspace';
import { dynamic } from '@/lib/dynamic';
import { getApiErrorMessage, getErrorMessage, logError } from '@/lib/error-utils';
import { formatCount } from '@/lib/format-number';
import { type MetricColumn, metricColumnKey } from '@/lib/metric-columns';
import { exportRuns } from '@/lib/run-export';
import { runKeys } from '@/lib/run-query-keys';
import { DEFAULT_RUNS_SORT } from '@/lib/run-sort';
import type { GroupingOption, RunsDensity, RunView } from '@/lib/run-types';
import { readStored, writeStored } from '@/lib/storage';
import { MAX_COMPARISON_RUNS, MAX_SUMMARY_COLUMNS } from '@/lib/validation/runs.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { AddColumnPicker } from './components/add-column-picker';
import { ARCHIVE_NAMES_SHOWN, ArchiveRunsDialog } from './components/archive-runs-dialog';
import { FilterChipBar } from './components/filter-chip-bar';
import { RunsNoMatches } from './components/runs-empty-state';
import { RunsOnboarding } from './components/runs-onboarding';
import { RunsSkeleton, RunsTableSkeleton } from './components/runs-skeleton';
import { RunsTableFooter } from './components/runs-table-footer';
import { RunsToolbar } from './components/runs-toolbar';
import { SelectionToolbar } from './components/selection-toolbar';
import { useDockedSelectionBar } from './hooks/use-docked-selection-bar';
import { useExperimentNames } from './hooks/use-experiment-names';
import { useFontGeneration } from './hooks/use-font-generation';
import { useRunsFilters } from './hooks/use-runs-filters';
import { useRunsSelection } from './hooks/use-runs-selection';
import { useRunsSummary } from './hooks/use-runs-summary';
import { FOOTER_CONTROLS_WIDTH } from './lib/narrow-container';
import { STATUS_OPTIONS } from './lib/run-filters';
import {
  ARCHIVE_DENIED,
  commandRefusal,
  runArchiveSignature,
  runWriteErrorMessage,
} from './lib/run-write';
import { buildSummaryColumns } from './lib/summary-columns';

const RunsTable = dynamic(() => import('./components/runs-table').then((m) => m.RunsTable), {
  loading: () => <RunsTableSkeleton />,
});

const RUNS_PAGE_SIZE = 50;
// `GET /runs` caps `limit` at 200.
const EXPORT_PAGE_SIZE = 200;
const ARCHIVE_CONCURRENCY = 4;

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
    campaign: summary.campaign ?? undefined,
    seed: summary.seed ?? undefined,
    tags: summary.tags ?? [],
    durationHours: summary.duration_hours ?? undefined,
  };
}

const DENSITY_STORAGE_KEY = 'runs_density';

function getDensityFromStorage(): RunsDensity {
  const value = readStored(DENSITY_STORAGE_KEY);
  return value === 'comfortable' || value === 'compact' ? value : 'comfortable';
}

function storeDensity(density: RunsDensity): void {
  writeStored(DENSITY_STORAGE_KEY, density);
}

function RunsViewContent() {
  const [runs, setRuns] = useState<RunView[]>([]);
  const [facets, setFacets] = useState<RunFacets>();
  const [facetsError, setFacetsError] = useState<string | null>(null);
  const [total, setTotal] = useState(0);
  const [workspaceTotal, setWorkspaceTotal] = useState<number>();
  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [groupBy, setGroupBy] = useState<GroupingOption>('none');
  const requestControllerRef = useRef<AbortController | null>(null);
  const exportControllerRef = useRef<AbortController | null>(null);
  const [exporting, setExporting] = useState(false);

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
  const { isSwitching, principal, scopeKey, selectWorkspace } = useCurrentUser();
  const sourceLabel = (items?: RunFacets) =>
    items?.seed_source?.buckets.find((bucket) => bucket.value === filters.seedSource)?.label;
  const currentLabel = sourceLabel(facets);
  const allSources = useQuery({
    queryKey: runKeys.allStatusFacets(scopeKey),
    queryFn: () => runsAPI.facets({ status: STATUS_OPTIONS }),
    enabled: Boolean(hasLoaded && filters.seedSource && !currentLabel),
  });
  const sourceName = currentLabel ?? sourceLabel(allSources.data?.facets);
  const lookupFailed = filters.seedSource && !sourceName && allSources.isError;
  const missingLabel = lookupFailed
    ? 'Source unavailable'
    : allSources.isSuccess && allSources.fetchStatus === 'idle'
      ? 'Unknown source'
      : undefined;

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

  useEffect(() => () => exportControllerRef.current?.abort(), []);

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

  const navigate = useNavigate();
  const {
    selectedRunIds,
    selectedRuns,
    updateSelection,
    clearSelection,
    retainSelection,
    selectionCount,
  } = useRunsSelection(runs);

  const openCompare = useCallback(
    (runIds: readonly string[]) =>
      void navigate({ to: '/analytics/compare', search: { runs: runIds.join(',') } }),
    [navigate]
  );

  const handleCompare = useCallback(
    () => openCompare([...selectedRunIds]),
    [openCompare, selectedRunIds]
  );

  const exportRunsCsv = async () => {
    const controller = new AbortController();
    exportControllerRef.current = controller;
    setExporting(true);
    try {
      const exported = [...selectedRuns];
      let matched = exported.length;
      while (selectionCount === 0 && !matchesNothing) {
        const response = await runsAPI.list(
          { ...discoveryParams, limit: EXPORT_PAGE_SIZE, offset: exported.length },
          { signal: controller.signal }
        );
        if (controller.signal.aborted) return;
        matched = response.total;
        exported.push(...response.runs.map(toRunView));
        // An empty page cannot advance the offset, so stop rather than request it forever.
        if (response.runs.length === 0 || exported.length >= matched) break;
      }

      // Partial is worse than nothing: a short file reads as the whole filter.
      if (exported.length !== matched) {
        throw new Error(`the server returned ${exported.length} of ${matched} matching runs`);
      }
      const seedTrain = await runsAPI.seedTrain();
      if (controller.signal.aborted) return;
      await exportRuns(exported, { format: 'csv', seedTrain });
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err, { context: 'RunsView.exportFilter' });
      toast.error(`Could not export runs: ${getErrorMessage(err)}`);
    } finally {
      exportControllerRef.current = null;
      setExporting(false);
    }
  };

  const handleExport = () => {
    exportRunsCsv().catch((failure: unknown) =>
      toast.error(`Could not export runs: ${getErrorMessage(failure)}`)
    );
  };

  // Advisory only: a 403 the gate misses still reaches the summary toast.
  const canArchive = permitsWorkspaceWrite(principal?.active_workspace?.role, 'admin');
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [archiving, setArchiving] = useState(false);
  const archiveInFlight = useRef(false);
  const archiveReplay = useCommandReplay();

  const archiveSelected = useCallback(
    async (changeReason: RequiredChangeReason) => {
      if (archiveInFlight.current) return;
      archiveInFlight.current = true;
      setArchiving(true);
      const refusal = commandRefusal(ARCHIVE_DENIED);
      const failed: { id: string; name: string; reason: string }[] = [];
      try {
        for (let offset = 0; offset < selectedRuns.length; offset += ARCHIVE_CONCURRENCY) {
          const batch = selectedRuns.slice(offset, offset + ARCHIVE_CONCURRENCY);
          const results = await Promise.all(
            batch.map(async ({ id, name }) => {
              const replay = archiveReplay.forTarget(id);
              const attempt = replay.begin(
                runArchiveSignature(id, changeReason, changeReason.change_reason_note)
              );
              if (!attempt) {
                return { id, name, reason: 'An archive is already in progress for this run.' };
              }
              try {
                await runsAPI.archive(
                  id,
                  attempt.key,
                  changeReason,
                  changeReason.change_reason_note
                );
                replay.confirm(attempt);
                return null;
              } catch (error) {
                logError(error, { runId: id, operation: 'archiveRuns' });
                const refused = refusal(error);
                if (refused === null || refused.retain) replay.retain(attempt);
                else replay.refuse(attempt);
                return {
                  id,
                  name,
                  reason: refused?.error ?? runWriteErrorMessage(error, ARCHIVE_DENIED),
                };
              } finally {
                replay.finish();
              }
            })
          );
          for (const result of results) {
            if (result) failed.push(result);
          }
        }
      } finally {
        archiveInFlight.current = false;
        setArchiving(false);
      }
      setArchiveOpen(false);
      const archived = selectedRuns.length - failed.length;
      if (failed.length > 0) {
        const byReason = new Map<string, string[]>();
        for (const failure of failed) {
          const names = byReason.get(failure.reason);
          if (names) names.push(failure.name);
          else byReason.set(failure.reason, [failure.name]);
        }
        const clauses = [...byReason].map(
          ([failureReason, names]) => `${failureReason} (${nameList(names)})`
        );
        toast.error(
          `Archived ${archived} of ${countLabel(selectedRuns.length, 'run')}. ${clauses.join(' ')}`
        );
      } else {
        toast.success(`Archived ${countLabel(archived, 'run')}.`);
      }
      // `retainSelection`, not `updateSelection`: the latter takes the current page's selection,
      // so a cross-page selection would keep archived off-page rows and drop failed ones.
      retainSelection(new Set(failed.map((failure) => failure.id)));
      await loadData();
    },
    [archiveReplay, loadData, retainSelection, selectedRuns]
  );

  const [density, setDensityState] = useState<RunsDensity>(getDensityFromStorage);
  const setDensity = useCallback((next: RunsDensity) => {
    setDensityState(next);
    storeDensity(next);
  }, []);

  const neededExperimentIds = useMemo(() => {
    const ids = runs.flatMap((run) => (run.experimentId ? [run.experimentId] : []));
    return filters.experimentId ? [filters.experimentId, ...ids] : ids;
  }, [filters.experimentId, runs]);
  const experimentNames = useExperimentNames(
    Boolean(filters.experimentId) || groupBy === 'experiment',
    neededExperimentIds
  );

  const removeMetricColumn = useCallback(
    (column: MetricColumn) => {
      const key = metricColumnKey(column);
      setMetricColumns(metricColumns.filter((existing) => metricColumnKey(existing) !== key));
    },
    [metricColumns, setMetricColumns]
  );

  const runIds = useMemo(() => runs.map((run) => run.id), [runs]);
  const summary = useRunsSummary(runIds, metricColumns);
  // The generation makes the column model rebuild once the fonts load.
  const fontGeneration = useFontGeneration();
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

  const columnRef = useRef<HTMLDivElement>(null);
  const barRef = useRef<HTMLDivElement>(null);
  const dockedBar = useDockedSelectionBar(
    columnRef,
    barRef,
    FOOTER_CONTROLS_WIDTH,
    selectionCount > 0
  );

  const unitSymbols = useUnitSymbols();

  // Stable: the table memoises its column model on it.
  const compareOneRun = useCallback((run: RunView) => openCompare([run.id]), [openCompare]);

  // Toggles rather than adds: an add-only picker left a wrong column with no way out (#570).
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

  const firstLoad = loading && !hasLoaded;

  const onboarding = hasLoaded && total === 0 && !hasActiveFilters && workspaceTotal === 0;

  const demoWorkspace = switchableDemoWorkspace(principal);

  return (
    // `relative`: the selection bar is positioned against this column, not the viewport.
    <div ref={columnRef} className="relative flex min-h-0 flex-1 flex-col gap-4">
      <PageHeader
        className="shrink-0"
        title="Runs"
        titleProps={{ className: 'text-[1.875rem] leading-[1.1] tracking-[-0.015em]' }}
        actions={
          onboarding ? (
            demoWorkspace ? (
              <Button
                variant="secondary"
                disabled={isSwitching}
                onClick={() => {
                  void selectWorkspace(demoWorkspace.id).catch((error) => {
                    logError(error);
                    toast.error(`Could not open ${demoWorkspace.name}. Try again.`);
                  });
                }}
              >
                See a demo run
              </Button>
            ) : null
          ) : (
            <Button variant="cta" asChild>
              <Link to="/upload">
                <IconUpload aria-hidden="true" className="size-4" />
                Upload
              </Link>
            </Button>
          )
        }
      >
        <p className="text-muted-foreground mt-[7px] flex flex-wrap items-baseline gap-x-2 text-xs">
          {firstLoad && workspaceTotal === undefined ? (
            <span className="bg-muted block h-3 w-40 rounded" aria-hidden="true" />
          ) : onboarding ? null : (
            <>
              <span>
                <span className="font-mono tabular-nums">
                  {formatCount(workspaceTotal ?? total)}
                </span>{' '}
                runs in this workspace
              </span>
              {hasActiveFilters ? (
                <>
                  <span aria-hidden="true" className="text-muted-foreground/55">
                    ·
                  </span>
                  <span>
                    <span className="font-mono tabular-nums">{formatCount(total)}</span> match these
                    filters
                  </span>
                </>
              ) : null}
            </>
          )}
        </p>
      </PageHeader>

      {error || facetsError ? (
        <div className="shrink-0">
          <LoadError error={error ?? facetsError} onRetry={reload} />
        </div>
      ) : null}

      {summary.error ? (
        <div className="shrink-0">
          <LoadError error={summary.error} onRetry={summary.retry} />
        </div>
      ) : null}

      {firstLoad ? (
        <RunsSkeleton />
      ) : onboarding ? (
        <RunsOnboarding />
      ) : (
        <>
          <div className="shrink-0 space-y-3">
            {lookupFailed && (
              <LoadError error={allSources.error} onRetry={() => void allSources.refetch()} />
            )}
            <FilterChipBar
              filters={filters}
              onFiltersChange={updateFilters}
              onClearAll={clearFilters}
              facets={facets}
              seedSourceLabel={sourceName ?? missingLabel}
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
              exporting={exporting}
              showExport={selectionCount === 0}
              addColumn={
                <AddColumnPicker
                  unitSymbols={unitSymbols}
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
            onConfirm={(reason) => {
              archiveSelected(reason).catch((failure: unknown) => {
                toast.error(getApiErrorMessage(failure));
              });
            }}
          />

          {/* min-h-0: without it the flex item's automatic minimum is its content height and the
              column overflows instead of scrolling. */}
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

          {/* Placed after the table so that, docked, it follows the rows in the tab order. */}
          <SelectionToolbar
            ref={barRef}
            selectedCount={selectionCount}
            compareLimit={MAX_COMPARISON_RUNS}
            docked={dockedBar}
            onClearSelection={clearSelection}
            onExport={handleExport}
            onCompare={handleCompare}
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
      <Suspense fallback={<RunsSkeleton />}>
        <RunsViewContent />
      </Suspense>
    </PageContainer>
  );
}
