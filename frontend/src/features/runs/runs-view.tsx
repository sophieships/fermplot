import { IconUpload } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import { useCommandReplay } from '@/hooks/use-command-replay';
import { useUnitSymbols } from '@/hooks/use-unit-symbols';
import { listQuery, type RunFacets, runsAPI } from '@/lib/api/endpoints/runs';
import type { RequiredChangeReason } from '@/lib/change-reason';
import { countLabel } from '@/lib/count-label';
import { dynamic } from '@/lib/dynamic';
import { getApiErrorMessage, getErrorMessage, logError } from '@/lib/error-utils';
import { formatCount } from '@/lib/format-number';
import { type MetricColumn, metricColumnKey } from '@/lib/metric-columns';
import { runKeys } from '@/lib/run-query-keys';
import type { GroupingOption, RunsDensity, RunView } from '@/lib/run-types';
import { readStored, writeStored } from '@/lib/storage';
import { toast } from '@/lib/toast';
import { MAX_COMPARISON_RUNS, MAX_SUMMARY_COLUMNS } from '@/lib/validation/runs.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { AddColumnPicker } from './components/add-column-picker';
import { ARCHIVE_NAMES_SHOWN, ArchiveRunsDialog } from './components/archive-runs-dialog';
import { FilterChipBar } from './components/filter-chip-bar';
import { RunSetupButton } from './components/run-setup-button';
import { RunsNoMatches } from './components/runs-empty-state';
import { RunsSkeleton, RunsTableSkeleton } from './components/runs-skeleton';
import { RunsTableFooter } from './components/runs-table-footer';
import { RunsToolbar } from './components/runs-toolbar';
import { SelectionToolbar } from './components/selection-toolbar';
import { useDockedSelectionBar } from './hooks/use-docked-selection-bar';
import { useExperimentNames } from './hooks/use-experiment-names';
import { useFontGeneration } from './hooks/use-font-generation';
import { useRunsFilters } from './hooks/use-runs-filters';
import { RUNS_PAGE_SIZE, toRunView, useRunsList } from './hooks/use-runs-list';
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

const RunsOnboarding = dynamic(
  () => import('@/components/runs-onboarding').then((m) => m.RunsOnboarding),
  { loading: () => <RunsSkeleton /> }
);

const RunsTable = dynamic(() => import('./components/runs-table').then((m) => m.RunsTable), {
  loading: () => <RunsTableSkeleton />,
});

// `GET /runs` caps `limit` at 200.
const EXPORT_PAGE_SIZE = 200;
const ARCHIVE_CONCURRENCY = 4;

function nameList(names: readonly string[]): string {
  const shown = names.slice(0, ARCHIVE_NAMES_SHOWN);
  const overflow = names.length - shown.length;
  return overflow > 0 ? `${shown.join(', ')} and ${overflow} more` : shown.join(', ');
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
  const [groupBy, setGroupBy] = useState<GroupingOption>('none');
  const exportControllerRef = useRef<AbortController | null>(null);
  const [exporting, setExporting] = useState<'csv' | 'xlsx' | null>(null);

  const query = useRunsFilters();
  const {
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
  } = useRunsList(query);
  const {
    filters,
    metricColumns,
    setMetricColumns,
    page,
    setPage,
    sort,
    setSort,
    updateFilters,
    clearFilters,
    hasActiveFilters,
  } = query;
  const { principal, scopeKey } = useCurrentUser();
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

  useEffect(() => () => exportControllerRef.current?.abort(), []);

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

  const handleExport = async (format: 'csv' | 'xlsx') => {
    if (exportControllerRef.current) return;
    const controller = new AbortController();
    exportControllerRef.current = controller;
    setExporting(format);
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
      const [seedTrain, { exportRuns }, { exportMetricColumns }] = await Promise.all([
        runsAPI.seedTrain(),
        import('@/lib/run-export'),
        import('./lib/export-metric-columns'),
      ]);
      const metrics = await exportMetricColumns(exported, metricColumns, controller.signal);
      const applied = listQuery(discoveryParams);
      delete applied.limit;
      delete applied.offset;
      if (controller.signal.aborted) return;
      await exportRuns(exported, {
        format,
        seedTrain,
        metrics,
        filters: selectionCount ? 'Selected runs' : JSON.stringify(applied),
      });
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err, { context: 'RunsView.exportFilter' });
      toast.error(`Could not export runs: ${getErrorMessage(err)}`);
    } finally {
      exportControllerRef.current = null;
      setExporting(null);
    }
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

  const experimentNames = useExperimentNames(runs, filters.experimentId);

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

  return (
    // `relative`: the selection bar is positioned against this column, not the viewport.
    <div ref={columnRef} className="relative flex min-h-0 flex-1 flex-col gap-4">
      <PageHeader
        className="shrink-0"
        title="Runs"
        titleProps={{ className: 'text-[1.875rem] leading-[1.1] tracking-[-0.015em]' }}
        actions={
          !onboarding && (
            <>
              <RunSetupButton reload={reload} />
              <Button variant="cta" asChild>
                <Link to="/upload">
                  <IconUpload aria-hidden="true" className="size-4" />
                  Upload
                </Link>
              </Button>
            </>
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
        <div className="min-h-0 overflow-y-auto">
          <RunsOnboarding />
        </div>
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
              onExport={(format) => void handleExport(format)}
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

          {/* Leave room for rows between the sticky header and pagination at high zoom. */}
          <div className="min-h-56 flex-1">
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
            reload={reload}
            runIds={[...selectedRunIds]}
            compareLimit={MAX_COMPARISON_RUNS}
            docked={dockedBar}
            onClearSelection={clearSelection}
            onExport={(format) => void handleExport(format)}
            exporting={exporting}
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
