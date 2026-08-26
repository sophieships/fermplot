'use client';

import {
  IconArrowsJoin,
  IconChartLine,
  IconClock,
  IconLayoutGrid,
  IconRefresh,
  IconX,
} from '@tabler/icons-react';
import dynamic from 'next/dynamic';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useDebounce } from 'use-debounce';
import { EmptyState } from '@/components/empty-state';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge, StatusBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import { Toggle } from '@/components/ui/toggle';
import { useChartTheme } from '@/lib/chart-theme';
import type { RunSummary } from '@/lib/validation/runs.schema';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { ComparisonEmptyResult } from './components/comparison-empty-result';
import {
  ComparisonResultsTable,
  MissingSeriesSummary,
} from './components/comparison-results-table';
import { ComparisonWarnings } from './components/comparison-warning-cards';
import { useComparisonData } from './hooks/use-comparison-data';
import { useComparisonParams } from './hooks/use-comparison-params';
import { useRunColorSlots } from './hooks/use-run-color-slots';
import { RUN_LIBRARY_PAGE_SIZE, useRunLibrary } from './hooks/use-run-library';
import { metricLabel } from './lib/comparison-chart-options';
import { comparisonEmptyState } from './lib/comparison-empty-state';
import { withRunNames } from './lib/comparison-warnings';

// ECharts and react-window were 211 kB of the /analytics/compare first load.
// The run picker and the metric selector are usable long before a comparison
// resolves, so the plotting code arrives on demand instead.
const ComparisonChart = dynamic(
  () => import('./components/comparison-charts').then((m) => m.ComparisonChart),
  { ssr: false, loading: () => <Skeleton className="h-[420px] w-full" /> }
);

const SmallMultiplesGrid = dynamic(
  () => import('./components/comparison-charts').then((m) => m.SmallMultiplesGrid),
  { ssr: false, loading: () => <Skeleton className="h-[600px] w-full" /> }
);

// `data-[state=on]:bg-accent` alone is indistinguishable from the card behind it in
// both themes, so a segmented control looked like it had no selection at all.
const SEGMENTED_TOGGLE_CLASS =
  'data-[state=on]:bg-primary data-[state=on]:text-primary-foreground data-[state=on]:shadow-sm';

function RunSelectorRow({
  run,
  isSelected,
  onToggle,
  disabled,
}: {
  run: RunSummary;
  isSelected: boolean;
  onToggle: (id: string) => void;
  disabled: boolean;
}) {
  return (
    <label
      data-testid="run-selector-row"
      className="flex min-w-0 cursor-pointer items-center gap-2 rounded-md px-3 py-2 hover:bg-muted/50 has-disabled:cursor-not-allowed has-disabled:opacity-50"
    >
      <input
        type="checkbox"
        checked={isSelected}
        disabled={disabled}
        onChange={() => onToggle(String(run.id))}
        className="shrink-0"
      />
      <span className="text-sm font-medium truncate">{run.name}</span>
      {run.status && <StatusBadge status={run.status} className="text-xs shrink-0" />}
    </label>
  );
}

export default function ComparisonView() {
  const {
    selectedRunIds,
    selectedMetrics,
    alignmentMode,
    viewMode,
    addRun,
    removeRun,
    toggleMetric,
    setAlignmentMode,
    setViewMode,
    updateParams,
    compatibilityMode,
    setCompatibilityMode,
    eventAnchor,
    phaseFilter,
    requestedUnit,
    setContext,
  } = useComparisonParams();

  const library = useRunLibrary();
  const {
    availableMetrics,
    comparison,
    loading: comparisonLoading,
    error: comparisonError,
    fallbackNotice: alignmentFallbackNotice,
    reload: loadComparison,
  } = useComparisonData(
    {
      selectedRunIds,
      selectedMetrics,
      alignmentMode,
      eventAnchor,
      phaseFilter,
      requestedUnit,
      compatibilityMode,
    },
    setAlignmentMode
  );

  const [selectionNotice, setSelectionNotice] = useState<string | null>(null);
  // The URL owns the Context values so they survive a reload or a shared link; the
  // draft exists only so typing does not push a history entry per keystroke.
  const urlContext = useMemo(
    () => ({ eventAnchor, phaseFilter, requestedUnit }),
    [eventAnchor, phaseFilter, requestedUnit]
  );
  const [contextDraft, setContextDraft] = useState(urlContext);
  const [debouncedContextDraft] = useDebounce(contextDraft, 300);
  const lastPushedContextRef = useRef(urlContext);
  const setContextRef = useRef(setContext);
  setContextRef.current = setContext;

  // Settled edits go to the URL.
  useEffect(() => {
    const pushed = lastPushedContextRef.current;
    if (
      debouncedContextDraft.eventAnchor === pushed.eventAnchor &&
      debouncedContextDraft.phaseFilter === pushed.phaseFilter &&
      debouncedContextDraft.requestedUnit === pushed.requestedUnit
    ) {
      return;
    }
    lastPushedContextRef.current = debouncedContextDraft;
    setContextRef.current(debouncedContextDraft);
  }, [debouncedContextDraft]);

  // A URL that changed elsewhere (back, forward, a pasted link) wins over the draft.
  useEffect(() => {
    const pushed = lastPushedContextRef.current;
    if (
      urlContext.eventAnchor === pushed.eventAnchor &&
      urlContext.phaseFilter === pushed.phaseFilter &&
      urlContext.requestedUnit === pushed.requestedUnit
    ) {
      return;
    }
    lastPushedContextRef.current = urlContext;
    setContextDraft(urlContext);
  }, [urlContext]);

  // One assignment for the whole surface: the overlay, the small multiples, the
  // legend and the table all colour a run through this map.
  const runSlots = useRunColorSlots(selectedRunIds);
  const chartTheme = useChartTheme();

  const runLookup = useMemo(() => {
    const lookup = new Map<string, { id: string; name: string }>();
    for (const run of comparison?.runs ?? []) {
      lookup.set(String(run.id), { id: String(run.id), name: run.name });
    }
    for (const run of library.cache.values()) {
      lookup.set(String(run.id), { id: String(run.id), name: run.name });
    }
    return lookup;
  }, [comparison, library.cache]);
  const selectedRuns = selectedRunIds.map(
    (runId) => runLookup.get(runId) ?? { id: runId, name: runId }
  );
  const workspaceHasNoRuns =
    !library.loading && !library.error && library.total === 0 && library.settledSearch === '';
  const runNames = useMemo(() => {
    const names = new Map<string, string>();
    for (const [runId, run] of runLookup) {
      names.set(runId, run.name);
    }
    return names;
  }, [runLookup]);

  const emptyState = useMemo(
    () => (comparison ? comparisonEmptyState(comparison, runNames) : null),
    [comparison, runNames]
  );

  const toggleRun = useCallback(
    (runId: string) => {
      if (selectedRunIds.includes(runId)) {
        removeRun(runId);
        setSelectionNotice(null);
      } else if (selectedRunIds.length >= MAX_COMPARISON_RUNS) {
        setSelectionNotice(`Comparisons are limited to ${MAX_COMPARISON_RUNS} runs.`);
      } else {
        addRun(runId);
        setSelectionNotice(null);
      }
    },
    [selectedRunIds, addRun, removeRun]
  );

  const clearMetrics = useCallback(() => {
    updateParams({ selectedMetrics: [] });
  }, [updateParams]);

  return (
    <div className="px-4 py-4 lg:px-6 2xl:px-8">
      <PageHeader
        className="mb-4 border-b pb-4"
        title="Compare Runs"
        actions={
          <>
            <div
              className="flex items-center gap-1 rounded-md border p-0.5"
              data-testid="view-toggle"
            >
              <Toggle
                pressed={viewMode === 'overlay'}
                onPressedChange={() => setViewMode('overlay')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Overlay view"
              >
                <IconChartLine className="mr-1 h-4 w-4" />
                Overlay
              </Toggle>
              <Toggle
                pressed={viewMode === 'grid'}
                onPressedChange={() => setViewMode('grid')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Grid view"
              >
                <IconLayoutGrid className="mr-1 h-4 w-4" />
                Grid
              </Toggle>
            </div>
            <div
              className="flex items-center gap-1 rounded-md border p-0.5"
              data-testid="alignment-toggle"
            >
              <Toggle
                pressed={alignmentMode === 'absolute'}
                onPressedChange={() => setAlignmentMode('absolute')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Absolute time"
              >
                <IconClock className="mr-1 h-4 w-4" />
                Absolute
              </Toggle>
              <Toggle
                pressed={alignmentMode === 'relative'}
                onPressedChange={() => setAlignmentMode('relative')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Relative time"
              >
                <IconArrowsJoin className="mr-1 h-4 w-4" />
                Relative
              </Toggle>
            </div>
            <div
              className="flex items-center gap-1 rounded-md border p-0.5"
              data-testid="compatibility-toggle"
            >
              <Toggle
                pressed={compatibilityMode === 'warn'}
                onPressedChange={() => setCompatibilityMode('warn')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Warn compatibility mode"
              >
                Warn
              </Toggle>
              <Toggle
                pressed={compatibilityMode === 'strict'}
                onPressedChange={() => setCompatibilityMode('strict')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Strict compatibility mode"
              >
                Strict
              </Toggle>
            </div>
            {/* The comparison already reloads when the selection settles; this is the
                explicit submit for a reader who wants it now, and the one cta the
                screen is allowed. */}
            <Button
              variant="cta"
              onClick={loadComparison}
              disabled={selectedRunIds.length === 0}
              data-testid="run-comparison-button"
            >
              Compare
            </Button>
          </>
        }
      >
        <div className="mt-2 flex flex-wrap gap-2" data-testid="selected-runs-chips">
          {selectedRuns.length === 0 ? (
            <span className="text-sm text-muted-foreground">No runs selected</span>
          ) : (
            selectedRuns.map((run) => (
              <Badge
                key={run.id}
                variant="secondary"
                className="flex max-w-72 items-center gap-1 pr-1"
                data-testid={`selected-run-chip-${run.id}`}
              >
                <span className="truncate">{run.name}</span>
                <button
                  type="button"
                  onClick={() => removeRun(String(run.id))}
                  aria-label={`Remove ${run.name}`}
                  className="ml-1 rounded-sm hover:bg-muted"
                >
                  <IconX className="h-3 w-3" />
                </button>
              </Badge>
            ))
          )}
        </div>
        {selectedMetrics.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-2" data-testid="selected-metrics-chips">
            {selectedMetrics.map((metric) => (
              <Badge key={metric} variant="outline" className="text-xs">
                {metric}
              </Badge>
            ))}
          </div>
        )}
      </PageHeader>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div
          className={`${selectedRunIds.length > 0 ? 'order-1' : 'order-2'} min-w-0 space-y-4 xl:order-1`}
        >
          <Card className="min-h-[520px]">
            <CardHeader className="border-b pb-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <CardTitle className="text-base">Analysis</CardTitle>
                  {comparison && (
                    <p className="mt-1 text-sm text-muted-foreground">
                      {comparison.runs.length} runs · {comparison.metrics.length} metrics ·{' '}
                      {comparison.alignment.mode} time
                    </p>
                  )}
                </div>
                {selectedRunIds.length > 0 && (
                  <div className="flex items-center gap-2">
                    {comparisonLoading && comparison && (
                      <Badge variant="outline" className="text-xs">
                        Updating
                      </Badge>
                    )}
                    <Button variant="outline" size="sm" onClick={loadComparison}>
                      <IconRefresh className="mr-2 h-4 w-4" />
                      Retry
                    </Button>
                  </div>
                )}
              </div>
            </CardHeader>
            <CardContent className="p-4">
              {selectedRunIds.length === 0 ? (
                <EmptyState
                  className="h-[420px]"
                  icon={IconChartLine}
                  title={workspaceHasNoRuns ? 'Nothing to compare' : 'No runs selected'}
                  description={
                    workspaceHasNoRuns
                      ? 'This workspace has no runs to compare'
                      : 'Select runs from the side rail to begin comparison'
                  }
                />
              ) : comparisonError ? (
                <div className="flex h-[420px] flex-col items-center justify-center gap-3 text-center">
                  <p className="text-sm text-destructive">
                    {withRunNames(comparisonError, runNames)}
                  </p>
                  <Button variant="outline" size="sm" onClick={loadComparison}>
                    Retry
                  </Button>
                </div>
              ) : comparisonLoading && !comparison ? (
                <div className="flex h-[420px] items-center justify-center">
                  <div className="h-6 w-6 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
                </div>
              ) : comparison ? (
                <div className="space-y-4">
                  {alignmentFallbackNotice && (
                    <Alert
                      variant="info"
                      className="px-3 py-2"
                      data-testid="alignment-fallback-notice"
                    >
                      <AlertDescription className="block">
                        {alignmentFallbackNotice}
                      </AlertDescription>
                    </Alert>
                  )}
                  <ComparisonWarnings comparison={comparison} runNames={runNames} />
                  {emptyState ? (
                    <ComparisonEmptyResult state={emptyState} />
                  ) : (
                    /* Keyed so switching view clears a failure from the other one. */
                    <FeatureErrorBoundary
                      key={viewMode}
                      featureName="The comparison chart"
                      minHeightClassName="min-h-[420px]"
                    >
                      {viewMode === 'grid' ? (
                        <SmallMultiplesGrid comparison={comparison} runSlots={runSlots} />
                      ) : (
                        <ComparisonChart comparison={comparison} runSlots={runSlots} />
                      )}
                    </FeatureErrorBoundary>
                  )}
                </div>
              ) : (
                <div className="flex h-[420px] items-center justify-center text-sm text-muted-foreground">
                  No comparison data returned.
                </div>
              )}
            </CardContent>
          </Card>

          {comparison && (
            <Card>
              <CardHeader className="border-b pb-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <CardTitle className="text-base">Series Table</CardTitle>
                  <Badge variant="outline" className="text-xs">
                    {comparison.series.length} series
                  </Badge>
                </div>
              </CardHeader>
              <CardContent className="p-0">
                <ComparisonResultsTable
                  comparison={comparison}
                  runNames={runNames}
                  runSlots={runSlots}
                  theme={chartTheme}
                />
                <MissingSeriesSummary comparison={comparison} runNames={runNames} />
              </CardContent>
            </Card>
          )}
        </div>

        <aside
          className={`${selectedRunIds.length > 0 ? 'order-2' : 'order-1'} space-y-4 xl:sticky xl:top-4 xl:order-2 xl:max-h-[calc(100vh-2rem)] xl:overflow-y-auto`}
        >
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-base">Runs</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <Input
                placeholder="Search runs..."
                value={library.search}
                onChange={(event) => library.setSearch(event.target.value)}
                data-testid="run-search-input"
              />
              <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
                <span>
                  {workspaceHasNoRuns
                    ? 'No runs available'
                    : `${selectedRunIds.length} selected · max ${MAX_COMPARISON_RUNS}`}
                </span>
                <span>{library.total} matching runs</span>
              </div>
              {selectionNotice && (
                <output className="block text-xs text-destructive">{selectionNotice}</output>
              )}

              {library.error ? (
                <div className="flex flex-col items-center gap-2 py-4 text-center">
                  <p className="text-sm text-destructive">{library.error}</p>
                  <Button variant="outline" size="sm" onClick={library.reload}>
                    Retry
                  </Button>
                </div>
              ) : library.loading ? (
                <div className="flex justify-center py-6">
                  <div className="h-5 w-5 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
                </div>
              ) : (
                <fieldset
                  className="m-0 max-h-72 min-w-0 space-y-0.5 overflow-y-auto border-0 p-0"
                  aria-label="Available runs"
                >
                  {library.runs.length === 0 ? (
                    <p className="py-4 text-center text-sm text-muted-foreground">
                      {library.search ? 'No runs match your search' : 'No runs available'}
                    </p>
                  ) : (
                    library.runs.map((run) => (
                      <RunSelectorRow
                        key={run.id}
                        run={run}
                        isSelected={selectedRunIds.includes(String(run.id))}
                        onToggle={toggleRun}
                        disabled={
                          !selectedRunIds.includes(String(run.id)) &&
                          selectedRunIds.length >= MAX_COMPARISON_RUNS
                        }
                      />
                    ))
                  )}
                </fieldset>
              )}
              {library.total > 0 && (
                <div className="flex items-center justify-between border-t pt-3">
                  <span className="text-xs text-muted-foreground">
                    Page {Math.floor(library.offset / RUN_LIBRARY_PAGE_SIZE) + 1} of{' '}
                    {Math.ceil(library.total / RUN_LIBRARY_PAGE_SIZE)}
                  </span>
                  <div className="flex gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={library.offset === 0}
                      onClick={() =>
                        library.setOffset(Math.max(0, library.offset - RUN_LIBRARY_PAGE_SIZE))
                      }
                    >
                      Previous
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={library.offset + RUN_LIBRARY_PAGE_SIZE >= library.total}
                      onClick={() => library.setOffset(library.offset + RUN_LIBRARY_PAGE_SIZE)}
                    >
                      Next
                    </Button>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>

          {selectedRunIds.length > 0 && (
            <>
              <Card>
                <CardHeader className="pb-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <CardTitle className="text-base">Metrics</CardTitle>
                    {selectedMetrics.length > 0 && (
                      <Button variant="ghost" size="sm" onClick={clearMetrics}>
                        Show all
                      </Button>
                    )}
                  </div>
                </CardHeader>
                <CardContent>
                  {comparisonLoading && availableMetrics.length === 0 ? (
                    <div className="h-10 animate-pulse rounded-md bg-muted" />
                  ) : availableMetrics.length === 0 ? (
                    <p className="text-sm text-muted-foreground">
                      {emptyState?.kind === 'no-data'
                        ? 'These runs hold no measurements, so there are no metrics to pick.'
                        : 'The selected runs returned no numeric metrics.'}
                    </p>
                  ) : (
                    <div className="flex flex-wrap gap-2" data-testid="metric-selector">
                      {availableMetrics.map((metric) => {
                        const selected =
                          selectedMetrics.length === 0 ||
                          selectedMetrics.includes(metric.variable_name);
                        return (
                          <Button
                            key={metric.variable_name}
                            variant={selected ? 'default' : 'outline'}
                            size="sm"
                            onClick={() => toggleMetric(metric.variable_name)}
                            data-testid={`metric-toggle-${metric.variable_name}`}
                          >
                            {metricLabel(metric)}
                          </Button>
                        );
                      })}
                    </div>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-base">Context</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                  <p className="text-xs text-muted-foreground">
                    All optional. Leave blank to compare every point on run-relative time.
                  </p>
                  <div className="space-y-1.5">
                    <Label htmlFor="comparison-event-anchor">
                      Event anchor{' '}
                      <span className="font-normal text-muted-foreground">(optional)</span>
                    </Label>
                    <Input
                      id="comparison-event-anchor"
                      placeholder="e.g. inoculation"
                      value={contextDraft.eventAnchor}
                      onChange={(event) =>
                        setContextDraft((draft) => ({
                          ...draft,
                          eventAnchor: event.target.value,
                        }))
                      }
                      aria-describedby="comparison-event-anchor-help"
                      data-testid="event-anchor-input"
                    />
                    <p id="comparison-event-anchor-help" className="text-xs text-muted-foreground">
                      Re-times every run so t=0 is this event.
                    </p>
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="comparison-phase-filter">
                      Phase filter{' '}
                      <span className="font-normal text-muted-foreground">(optional)</span>
                    </Label>
                    <Input
                      id="comparison-phase-filter"
                      placeholder="e.g. production"
                      value={contextDraft.phaseFilter}
                      onChange={(event) =>
                        setContextDraft((draft) => ({
                          ...draft,
                          phaseFilter: event.target.value,
                        }))
                      }
                      aria-describedby="comparison-phase-filter-help"
                      data-testid="phase-filter-input"
                    />
                    <p id="comparison-phase-filter-help" className="text-xs text-muted-foreground">
                      Keeps only points inside a named process phase.
                    </p>
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="comparison-requested-unit">
                      Requested unit{' '}
                      <span className="font-normal text-muted-foreground">(optional)</span>
                    </Label>
                    <Input
                      id="comparison-requested-unit"
                      placeholder="e.g. g/L"
                      value={contextDraft.requestedUnit}
                      onChange={(event) =>
                        setContextDraft((draft) => ({
                          ...draft,
                          requestedUnit: event.target.value,
                        }))
                      }
                      aria-describedby="comparison-requested-unit-help"
                      data-testid="requested-unit-input"
                    />
                    <p
                      id="comparison-requested-unit-help"
                      className="text-xs text-muted-foreground"
                    >
                      Converts every series to this unit where the conversion is safe.
                    </p>
                  </div>
                </CardContent>
              </Card>
            </>
          )}
        </aside>
      </div>
    </div>
  );
}

export { mostActionableComparisonError } from './lib/comparison-errors';
