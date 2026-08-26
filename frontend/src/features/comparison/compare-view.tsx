'use client';

import { IconRefresh } from '@tabler/icons-react';
import dynamic from 'next/dynamic';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { MetricChipBar } from '@/features/runs/components/metric-chip-bar';
import { parseMetricPreset, presetForSelection } from '@/features/runs/lib/metric-presets';
import { useChartTheme } from '@/lib/chart-theme';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { AddRunsSheet } from './components/add-runs-sheet';
import { CohortMobileSheet } from './components/cohort-mobile-sheet';
import { CohortPanelGrid } from './components/cohort-panel-grid';
import { CohortStrip } from './components/cohort-strip';
import { CohortSummaryTable } from './components/cohort-summary-table';
import { CohortTableSheet } from './components/cohort-table-sheet';
import { CompareAxisNote } from './components/compare-axis-note';
import { CompareControls } from './components/compare-controls';
import { CompareHeader } from './components/compare-header';
import { CompareEmptyState, CompareSkeleton } from './components/compare-states';
import { ComparisonEmptyResult } from './components/comparison-empty-result';
import { FailedRunBanner } from './components/failed-run-banner';
import { useCohortPanels } from './hooks/use-cohort-panels';
import { useCompareExports } from './hooks/use-compare-exports';
import { useComparisonParams } from './hooks/use-comparison-params';
import { useRunColorSlots } from './hooks/use-run-color-slots';
import { useRunLibrary } from './hooks/use-run-library';
import { alignmentRequestFields } from './lib/compare-alignment';
import { defaultSummaryColumns } from './lib/compare-summary';
import { withRunNames } from './lib/comparison-warnings';
import {
  cohortLabel,
  type RecentCohort,
  readRecentCohorts,
  rememberCohort,
} from './lib/recent-cohorts';

// ECharts is the largest thing on this route and Overlay is the exception mode, so its
// chart is fetched only when a reader asks for it.
const CompareOverlay = dynamic(
  () => import('./components/compare-overlay').then((m) => m.CompareOverlay),
  { ssr: false, loading: () => <Skeleton className="h-[340px] w-full" /> }
);

/**
 * Compare: a cohort of runs, one panel per metric, one cursor across all of them (#569).
 *
 * The screen this replaced was a 700px canvas beside a 360px run rail that never collapsed,
 * with the run→colour mapping changing whenever the metric filter did. Three decisions
 * carry the redesign, and everything here follows from them:
 *
 * - **Colour is the run.** A run takes a `--chart-n` slot on entry and keeps it in its
 *   chip, in every panel, in the hover card and in the table. Metric chips carry no swatch.
 * - **The cohort strip is the legend**, so the rail is gone and the grid keeps the full
 *   content width at every breakpoint.
 * - **Alignment is named by meaning**, because "Absolute | Relative" said nothing about
 *   fermentation and defaulted to the one that renders six runs as six islands.
 */
export default function CompareView() {
  const params = useComparisonParams();
  const { selectedRunIds, selectedMetrics, preset, showAll, alignment, viewMode, units, columns } =
    params;

  const theme = useChartTheme();
  const [addRunsOpen, setAddRunsOpen] = useState(false);
  const [cohortSheetOpen, setCohortSheetOpen] = useState(false);
  const [tableCode, setTableCode] = useState<string | null>(null);
  const [recent, setRecent] = useState<readonly RecentCohort[]>([]);

  // One page of runs, for the names the cohort chips need *before* the comparison lands:
  // the URL carries run ids, so a reloaded Compare knows which runs are in the cohort long
  // before it knows what they are called, and a strip of UUIDs is not a legend.
  const library = useRunLibrary();
  const { event_anchor: eventAnchor } = alignmentRequestFields(alignment);

  const runSlots = useRunColorSlots(selectedRunIds);
  const slotColor = useCallback(
    (slot: number) => theme.series[slot % theme.series.length],
    [theme]
  );

  // The whole chain from URL to panels: which metrics are plotted, what the server was
  // asked, what came back, and what the panels and bands are once units have had their say.
  const cohortData = useCohortPanels({
    runIds: selectedRunIds,
    selectedMetrics,
    preset,
    showAll,
    alignment,
    units,
    runSlots,
    runCache: library.cache,
    onAlignmentFallback: params.setAlignment,
  });
  const {
    metrics,
    availableCodes,
    plottedCodes,
    plottedMetrics,
    cappedOut,
    comparison,
    loading,
    error,
    fallbackNotice,
    reload,
    runsById,
    runNames,
    failedRunIds,
    cohort,
    panels,
    xDomain,
    eventBands,
    missingAnchorRunIds,
    diagnostics,
    emptyResult,
    axisMode,
    metricsLoading,
  } = cohortData;

  const summaryColumns = useMemo(
    () => (columns.length > 0 ? columns : defaultSummaryColumns(plottedCodes)),
    [columns, plottedCodes]
  );

  // What the cohort is called: the row in the empty state's recent list, and the name its
  // export bundle is filed under. One derivation, so a reader who saves a cohort and then
  // exports it gets the same words twice.
  const cohortName = useMemo(
    () => cohortLabel(selectedRunIds.map((runId) => runNames.get(runId) ?? runId)),
    [selectedRunIds, runNames]
  );

  // The list is read once on the client: `localStorage` is not available during the
  // server render, and reading it in the body would make the first paint differ.
  useEffect(() => setRecent(readRecentCohorts()), []);

  // The label describes a cohort; it does not identify one. Names arrive with the runs and
  // can arrive again from the run library, and re-running the effect below for each of
  // those would keep re-writing the entry and bumping the recent list's order around. A
  // ref, synced in its own effect declared first, keeps the current label out of the
  // identity while still handing the effect the current one.
  const cohortNameRef = useRef(cohortName);
  useEffect(() => {
    cohortNameRef.current = cohortName;
  }, [cohortName]);

  // A cohort is remembered once it has actually drawn something, not on every keystroke
  // of the URL: a half-typed `?runs=` is not a cohort anyone will want back. The deps are
  // the cohort's own — `useComparisonParams` memoises both arrays on the raw query
  // strings, so their identity changes exactly when `?runs=` or `?metrics=` does.
  useEffect(() => {
    if (!comparison || selectedRunIds.length < 2) return;
    setRecent(
      rememberCohort({
        runIds: [...selectedRunIds],
        metrics: selectedMetrics ? [...selectedMetrics] : null,
        preset,
        alignment,
        openedAt: Date.now(),
        label: cohortNameRef.current,
      })
    );
  }, [comparison, selectedRunIds, selectedMetrics, preset, alignment]);

  const { exportPanel, exportCsv, exportBundle, exportError } = useCompareExports({
    panels,
    xDomain,
    eventBands,
    alignment,
    cohortName,
  });

  const restore = useCallback(
    (cohortEntry: RecentCohort) =>
      params.restore({
        selectedRunIds: cohortEntry.runIds,
        selectedMetrics: cohortEntry.metrics,
        // The stored value is a string; anything the presets no longer recognise falls
        // back to the default rather than restoring a preset that does not exist.
        preset: parseMetricPreset(cohortEntry.preset),
        alignment: cohortEntry.alignment,
      }),
    [params]
  );

  const header = (
    <CompareHeader
      runCount={selectedRunIds.length}
      plottedMetricCount={plottedCodes.length}
      availableMetricCount={metrics.length}
      xDomain={xDomain}
      alignment={alignment}
      onAddRuns={() => setAddRunsOpen(true)}
      onExportBundle={exportBundle}
      exportDisabled={panels.length === 0}
    />
  );

  if (selectedRunIds.length === 0) {
    return (
      <div className="px-4 py-5 lg:px-6 2xl:px-8">
        {header}
        <CompareEmptyState
          onAddRuns={() => setAddRunsOpen(true)}
          recent={recent}
          onRestore={restore}
          slotColor={slotColor}
        />
        <AddRunsSheet
          open={addRunsOpen}
          onOpenChange={setAddRunsOpen}
          cohort={cohort}
          cap={MAX_COMPARISON_RUNS}
          onApply={params.setRuns}
        />
      </div>
    );
  }

  return (
    <FeatureErrorBoundary featureName="Compare">
      <div className="min-w-0 px-4 py-5 lg:px-6 2xl:px-8">
        {header}

        {/* At 375 the strip becomes a sheet behind a trigger that still shows the slot
            colours; at every other width the strip itself is the legend. */}
        <div className="max-sm:hidden">
          <CohortStrip
            runs={cohort}
            cap={MAX_COMPARISON_RUNS}
            slotColor={slotColor}
            onRemove={params.removeRun}
            onAddRuns={() => setAddRunsOpen(true)}
          />
        </div>
        <div className="sm:hidden">
          <CohortMobileSheet
            runs={cohort}
            cap={MAX_COMPARISON_RUNS}
            slotColor={slotColor}
            open={cohortSheetOpen}
            onOpenChange={setCohortSheetOpen}
            onRemove={params.removeRun}
            onAddRuns={() => {
              setCohortSheetOpen(false);
              setAddRunsOpen(true);
            }}
          />
        </div>

        {failedRunIds.size > 0 && (
          <FailedRunBanner
            failed={[...failedRunIds].map((runId) => runNames.get(runId) ?? runId)}
            plotted={selectedRunIds.length - failedRunIds.size}
            total={selectedRunIds.length}
            onRetry={reload}
          />
        )}

        {fallbackNotice && (
          <Alert variant="info" className="mt-3 px-3 py-2" data-testid="alignment-fallback-notice">
            <AlertDescription className="block">{fallbackNotice}</AlertDescription>
          </Alert>
        )}

        <div className="mt-3">
          <MetricChipBar
            metrics={metrics}
            selected={plottedMetrics}
            slotColor={slotColor}
            onChange={params.setMetrics}
            // Colour is the run here, so a metric chip carries no swatch.
            showSwatch={false}
            pickerLabel={`Search ${metrics.length} metrics in this cohort`}
          />
        </div>

        <div className="mt-3">
          <CompareControls
            preset={presetForSelection(plottedCodes, availableCodes)}
            onPresetChange={params.setPreset}
            alignment={alignment}
            onAlignmentChange={params.setAlignment}
            units={units}
            onUnitsChange={params.setUnits}
            viewMode={viewMode}
            onViewModeChange={params.setViewMode}
          />
        </div>

        {exportError && (
          <output className="mt-2 block text-sm text-destructive">{exportError}</output>
        )}

        <div className="mt-4">
          {error ? (
            <div className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed py-16 text-center">
              <p className="text-sm text-destructive">{withRunNames(error, runNames)}</p>
              <Button variant="outline" size="sm" onClick={reload}>
                <IconRefresh aria-hidden="true" />
                Retry
              </Button>
            </div>
          ) : (loading || metricsLoading) && !comparison ? (
            // The resolved count as soon as the catalog has one, so the grid does not
            // change shape under the reader when the response lands.
            <CompareSkeleton
              panelCount={plottedCodes.length > 0 ? plottedCodes.length : undefined}
            />
          ) : panels.length === 0 || !xDomain ? (
            // Named, not "no data": the reasons a cohort comes back empty are the
            // reader's own controls as often as they are the runs, and the state says
            // which — the diagnostics the response carried are what tell them apart.
            <div className="rounded-lg border border-dashed">
              {availableCodes.length === 0 ? (
                <p className="py-16 text-center text-sm text-muted-foreground">
                  These runs hold no curated measurements, so there is nothing to compare.
                </p>
              ) : plottedCodes.length === 0 ? (
                // No request was made and none is owed: the way out is the Add metric
                // picker in the chip bar directly above, and a second button here would
                // be a second answer to that.
                <p className="py-16 text-center text-sm text-muted-foreground">
                  No metrics selected. Add one from the chip bar above to plot it.
                </p>
              ) : emptyResult ? (
                <ComparisonEmptyResult state={emptyResult} />
              ) : (
                <p className="py-16 text-center text-sm text-muted-foreground">
                  These runs hold no plottable measurements for the selected metrics.
                </p>
              )}
            </div>
          ) : viewMode === 'overlay' ? (
            <CompareOverlay
              panels={panels}
              xDomain={xDomain}
              xMode={axisMode}
              runStartMs={axisMode === 'clock' ? 0 : null}
              eventBands={eventBands}
              slotColor={slotColor}
            />
          ) : (
            <CohortPanelGrid
              panels={panels}
              groupId="compare-cohort"
              xDomain={xDomain}
              xMode={axisMode}
              runStartMs={axisMode === 'clock' ? 0 : null}
              eventBands={eventBands}
              units={units}
              slotColor={slotColor}
              onExportPanel={exportPanel}
              onExportCsv={exportCsv}
              onViewAsTable={setTableCode}
            />
          )}
        </div>

        {xDomain && panels.length > 0 && (
          <CompareAxisNote
            alignment={alignment}
            xDomain={xDomain}
            eventBands={eventBands}
            missingAnchorRunIds={missingAnchorRunIds}
            eventAnchor={eventAnchor ?? null}
            runNames={runNames}
            diagnostics={diagnostics}
            cappedOut={cappedOut}
          />
        )}

        {panels.length > 0 && (
          <div className="mt-4">
            <CohortSummaryTable
              cohort={cohort}
              runsById={runsById}
              panels={panels}
              metricOptions={metrics}
              columns={summaryColumns}
              onColumnsChange={params.setColumns}
              slotColor={slotColor}
              failedRunIds={failedRunIds}
            />
          </div>
        )}

        <AddRunsSheet
          open={addRunsOpen}
          onOpenChange={setAddRunsOpen}
          cohort={cohort}
          cap={MAX_COMPARISON_RUNS}
          onApply={params.setRuns}
        />
        <CohortTableSheet
          panel={tableCode === null ? null : (panels.find((p) => p.code === tableCode) ?? null)}
          xMode={axisMode}
          runStartMs={axisMode === 'clock' ? 0 : null}
          onOpenChange={(open) => !open && setTableCode(null)}
        />
      </div>
    </FeatureErrorBoundary>
  );
}
