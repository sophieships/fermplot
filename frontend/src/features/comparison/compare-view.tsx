'use client';

import { IconRefresh } from '@tabler/icons-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import { EligibilityExclusionNotice } from '@/components/charts/eligibility-exclusion-notice';
import { QualityExclusionNotice } from '@/components/charts/quality-exclusion-notice';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { SaveEvidenceDialog } from '@/features/boards/components/save-evidence-dialog';
import { MetricChipBar } from '@/features/runs/components/metric-chip-bar';
import { parseMetricPreset, presetForSelection } from '@/features/runs/lib/metric-presets';
import { useSlotColor } from '@/lib/chart-theme';
import { dynamic } from '@/lib/dynamic';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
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
import { useRunHighlight } from './hooks/use-run-highlight';
import { useRunLibrary } from './hooks/use-run-library';
import { alignmentRequestFields } from './lib/compare-alignment';
import { compareEvidenceDraft } from './lib/compare-evidence';
import { comparisonSeriesCounts, defaultSummaryColumns } from './lib/compare-summary';
import { comparisonShareUrl, comparisonSnapshot } from './lib/comparison-provenance';
import { withRunNames } from './lib/comparison-warnings';
import {
  cohortLabel,
  type RecentCohort,
  readRecentCohorts,
  recentCohortLabel,
  rememberCohort,
} from './lib/recent-cohorts';

// Loaded on demand: ECharts is the largest thing on this route and Overlay is the exception mode.
const CompareOverlay = dynamic(
  () => import('./components/compare-overlay').then((m) => m.CompareOverlay),
  { loading: () => <Skeleton className="h-[340px] w-full" /> }
);

export default function CompareView() {
  const params = useComparisonParams();
  const { scopeKey, isWorkspaceReady } = useCurrentUser();
  const {
    selectedRunIds,
    selectedMetrics,
    preset,
    showAll,
    showInvalidated,
    setShowInvalidated,
    alignment,
    viewMode,
    units,
    columns,
  } = params;

  const [addRunsOpen, setAddRunsOpen] = useState(false);
  const [cohortSheetOpen, setCohortSheetOpen] = useState(false);
  const [tableCode, setTableCode] = useState<string | null>(null);
  const [recent, setRecent] = useState<readonly RecentCohort[]>([]);

  const library = useRunLibrary();
  const { event_anchor: eventAnchor } = alignmentRequestFields(alignment);

  const runSlots = useRunColorSlots(selectedRunIds);
  const slotColor = useSlotColor();
  const highlight = useRunHighlight(selectedRunIds);

  const cohortData = useCohortPanels({
    runIds: selectedRunIds,
    selectedMetrics,
    preset,
    showAll,
    alignment,
    units,
    runSlots,
    runCache: library.cache,
    showInvalidated,
    onAlignmentFallback: params.setAlignment,
    snapshot: params.snapshot,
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
    exclusions,
    diagnostics,
    emptyResult,
    axisMode,
    metricsLoading,
    metricsError,
    reloadMetrics,
  } = cohortData;

  const summaryColumns = useMemo(
    () => (columns.length > 0 ? columns : defaultSummaryColumns(plottedCodes)),
    [columns, plottedCodes]
  );

  const cohortName = useMemo(
    () => cohortLabel(selectedRunIds.map((runId) => runNames.get(runId) ?? runId)),
    [selectedRunIds, runNames]
  );

  // Read on the client only: browser storage is not available during the server render.
  useEffect(() => setRecent(readRecentCohorts(scopeKey)), [scopeKey]);

  const recentEntry = useMemo(() => {
    const runs = selectedRunIds.map((runId) => ({
      name: runNames.get(runId) ?? runId,
      program: runsById.get(runId)?.program,
    }));
    return { label: recentCohortLabel(runs), runNames: runs.map((run) => run.name) };
  }, [selectedRunIds, runNames, runsById]);

  // The label is held in a ref, synced in its own effect declared first, so a name arriving
  // later from the run library does not re-run the remember effect and reorder the list.
  const recentEntryRef = useRef(recentEntry);
  useEffect(() => {
    recentEntryRef.current = recentEntry;
  }, [recentEntry]);

  // Remembered once something has drawn, not on every URL change; both arrays are memoised on the raw query strings.
  useEffect(() => {
    if (!comparison || selectedRunIds.length < 2) return;
    setRecent(
      rememberCohort(scopeKey, {
        runIds: [...selectedRunIds],
        metrics: selectedMetrics ? [...selectedMetrics] : null,
        preset,
        alignment,
        openedAt: Date.now(),
        ...recentEntryRef.current,
      })
    );
  }, [comparison, selectedRunIds, selectedMetrics, preset, alignment, scopeKey]);

  const [shareError, setShareError] = useState<string | null>(null);
  const provenance = useMemo(
    () => (comparison ? comparisonSnapshot(comparison) : undefined),
    [comparison]
  );
  const share = useCallback(() => {
    if (!comparison) return;
    (async () => {
      await navigator.clipboard.writeText(comparisonShareUrl(window.location.href, comparison));
      setShareError(null);
      toast.success('Comparison link copied');
    })().catch((error: unknown) => {
      logError(error);
      setShareError('The comparison link could not be copied. Try again.');
    });
  }, [comparison]);

  const { exportPanel, exportCsv, exportBundle, exportLongCsv, exportError } = useCompareExports({
    panels,
    xDomain,
    eventBands,
    alignment,
    cohortName,
    provenance,
  });

  const restore = useCallback(
    (cohortEntry: RecentCohort) =>
      params.restore({
        selectedRunIds: cohortEntry.runIds,
        selectedMetrics: cohortEntry.metrics,
        // A stored preset the presets no longer recognise falls back to the default.
        preset: parseMetricPreset(cohortEntry.preset),
        alignment: cohortEntry.alignment,
      }),
    [params]
  );

  // Checked once per visit, so a cohort emptied on the page stays empty.
  const reopenChecked = useRef(false);
  useEffect(() => {
    if (reopenChecked.current || !isWorkspaceReady) return;
    reopenChecked.current = true;
    const [last] = readRecentCohorts(scopeKey);
    if (last && selectedRunIds.length === 0 && !params.snapshot) restore(last);
  }, [isWorkspaceReady, scopeKey, selectedRunIds, params.snapshot, restore]);

  const header = (
    <CompareHeader
      runCount={selectedRunIds.length}
      plottedMetricCount={plottedCodes.length}
      availableMetricCount={metrics.length}
      xDomain={xDomain}
      alignment={alignment}
      onExportBundle={exportBundle}
      onExportLongCsv={exportLongCsv}
      onShare={share}
      exportDisabled={panels.length === 0}
      saveEvidence={
        <SaveEvidenceDialog
          variant="default"
          disabled={!comparison || panels.length === 0}
          build={() =>
            comparison
              ? compareEvidenceDraft({
                  runIds: selectedRunIds,
                  comparison,
                  alignment,
                  runNames,
                  metricNames: plottedMetrics.map((metric) => metric.name),
                  xDomain,
                  showInvalidated,
                  units,
                  eventBands,
                })
              : null
          }
        />
      }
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

        <div className="max-sm:hidden">
          <CohortStrip
            runs={cohort}
            cap={MAX_COMPARISON_RUNS}
            slotColor={slotColor}
            highlightRunId={highlight.runId}
            pinnedRunId={highlight.pinnedRunId}
            onHover={highlight.hover}
            onFocus={highlight.focus}
            onTogglePin={highlight.togglePin}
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
            pinnedRunId={highlight.pinnedRunId}
            onTogglePin={highlight.togglePin}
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
          <Alert
            variant="info"
            size="compact"
            className="mt-3"
            data-testid="alignment-fallback-notice"
          >
            <AlertDescription className="block">{fallbackNotice}</AlertDescription>
          </Alert>
        )}

        <div className="mt-3">
          <MetricChipBar
            metrics={metrics}
            selected={plottedMetrics}
            onChange={params.setMetrics}
            pickerLabel={`Search ${metrics.length} metrics in this cohort`}
          />
        </div>

        <div className="mt-3">
          <CompareControls
            showInvalidated={showInvalidated}
            onShowInvalidatedChange={setShowInvalidated}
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

        {shareError && (
          <output className="mt-2 block text-sm text-destructive">{shareError}</output>
        )}
        {exportError && (
          <output className="mt-2 block text-sm text-destructive">{exportError}</output>
        )}

        <div className="mt-4">
          {comparison && (error || metricsError) && (
            <Alert
              variant="error"
              layout="row"
              size="compact"
              className="mb-3 justify-between"
              data-testid="comparison-refresh-error"
            >
              <AlertDescription className="block">
                {error
                  ? withRunNames(error, runNames)
                  : `Could not load metrics: ${getApiErrorMessage(metricsError)}`}
              </AlertDescription>
              <Button variant="outline" size="sm" onClick={error ? reload : reloadMetrics}>
                <IconRefresh aria-hidden="true" />
                Retry
              </Button>
            </Alert>
          )}
          {metricsError && !comparison ? (
            <Alert variant="error" layout="row">
              <AlertDescription className="flex-1">
                {`Could not load metrics: ${getApiErrorMessage(metricsError)}`}
              </AlertDescription>
              <Button variant="outline" size="sm" onClick={reloadMetrics}>
                Retry
              </Button>
            </Alert>
          ) : error && !comparison ? (
            <div className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed py-16 text-center">
              <p className="text-sm text-destructive">{withRunNames(error, runNames)}</p>
              <Button variant="outline" size="sm" onClick={reload}>
                <IconRefresh aria-hidden="true" />
                Retry
              </Button>
            </div>
          ) : (loading || metricsLoading) && !comparison ? (
            <CompareSkeleton
              panelCount={plottedCodes.length > 0 ? plottedCodes.length : undefined}
            />
          ) : panels.length === 0 || !xDomain ? (
            <div className="rounded-lg border border-dashed">
              {availableCodes.length === 0 ? (
                <p className="py-16 text-center text-sm text-muted-foreground">
                  These runs hold no curated measurements, so there is nothing to compare.
                </p>
              ) : plottedCodes.length === 0 ? (
                <p className="py-16 text-center text-sm text-muted-foreground">
                  No metrics selected.
                </p>
              ) : emptyResult ? (
                <ComparisonEmptyResult
                  state={emptyResult}
                  onUseElapsed={() => params.setAlignment('elapsed')}
                />
              ) : (
                <p className="py-16 text-center text-sm text-muted-foreground">
                  These runs hold no plottable measurements for the selected metrics.
                </p>
              )}
            </div>
          ) : viewMode === 'overlay' ? (
            <CompareOverlay
              panels={panels}
              cohortRunCount={selectedRunIds.length}
              xDomain={xDomain}
              xMode={axisMode}
              clockOriginMs={axisMode === 'clock' ? 0 : null}
              eventBands={eventBands}
              slotColor={slotColor}
              highlightRunId={highlight.runId}
            />
          ) : (
            <CohortPanelGrid
              panels={panels}
              cohortRunCount={selectedRunIds.length}
              groupId="compare-cohort"
              xDomain={xDomain}
              xMode={axisMode}
              clockOriginMs={axisMode === 'clock' ? 0 : null}
              eventBands={eventBands}
              units={units}
              slotColor={slotColor}
              highlightRunId={highlight.runId}
              onExportPanel={exportPanel}
              onExportCsv={exportCsv}
              onViewAsTable={setTableCode}
            />
          )}
        </div>

        {showInvalidated && (
          <p role="status" className="my-2 text-xs text-warning">
            Diagnostic mode includes invalidated data. Bad points are marked and included in
            exports.
          </p>
        )}
        {comparison && (
          <div className="space-y-2">
            <EligibilityExclusionNotice
              exclusions={comparison.eligibility_exclusions}
              runNames={runNames}
            />
            <QualityExclusionNotice
              exclusions={comparison.quality_exclusions}
              runNames={runNames}
            />
          </div>
        )}

        {xDomain && panels.length > 0 && (
          <CompareAxisNote
            exclusions={exclusions}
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
              seriesCounts={comparison ? comparisonSeriesCounts(comparison) : new Map()}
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
          clockOriginMs={axisMode === 'clock' ? 0 : null}
          onOpenChange={(open) => !open && setTableCode(null)}
        />
      </div>
    </FeatureErrorBoundary>
  );
}
