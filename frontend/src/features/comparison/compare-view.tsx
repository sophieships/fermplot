import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import { EligibilityExclusionNotice } from '@/components/charts/eligibility-exclusion-notice';
import { MetricChipBar } from '@/components/charts/metric-chip-bar';
import { QualityExclusionNotice } from '@/components/charts/quality-exclusion-notice';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { useSlotColor } from '@/lib/chart-theme';
import { dynamic } from '@/lib/dynamic';
import { logError } from '@/lib/error-utils';
import { parseMetricPreset, presetForSelection } from '@/lib/metric-presets';
import { GAS_METRICS } from '@/lib/run-gas';
import { comparisonRunLimit } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { CohortPanelGrid } from './components/cohort-panel-grid';
import { CohortSummaryTable } from './components/cohort-summary-table';
import { CompareAxisNote } from './components/compare-axis-note';
import { CompareCohortStrip } from './components/compare-cohort-strip';
import { CompareControls } from './components/compare-controls';
import { CompareHeader } from './components/compare-header';
import { CompareSaveSelection } from './components/compare-save-selection';
import { CompareEmptyState, CompareSkeleton } from './components/compare-states';
import { ComparisonEmptyResult } from './components/comparison-empty-result';
import { FailedRunBanner } from './components/failed-run-banner';
import { useCohortPanels } from './hooks/use-cohort-panels';
import { useCompareExports } from './hooks/use-compare-exports';
import { useComparisonParams } from './hooks/use-comparison-params';
import { useRunColorSlots } from './hooks/use-run-color-slots';
import { useRunHighlight } from './hooks/use-run-highlight';
import { useRunLibrary } from './hooks/use-run-library';
import { anchorEventName, eventAlignmentId } from './lib/compare-alignment';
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

const CompareGasSeries = dynamic(
  () => import('./components/compare-gas-series').then((module) => module.CompareGasSeries),
  { loading: () => <CompareSkeleton panelCount={1} /> }
);

const AddRunsSheet = dynamic(
  () => import('./components/add-runs-sheet').then((module) => module.AddRunsSheet),
  { loading: () => <></> }
);

const CohortTableSheet = dynamic(
  () => import('./components/cohort-table-sheet').then((module) => module.CohortTableSheet),
  { loading: () => <></> }
);

const TreatmentSummaryTable = dynamic(
  () =>
    import('./components/treatment-summary-table').then((module) => module.TreatmentSummaryTable),
  { loading: () => <></> }
);

export default function CompareView() {
  const params = useComparisonParams();
  const { scopeKey, isWorkspaceReady } = useCurrentUser();
  const {
    selectedRunIds,
    group,
    spread,
    selectedMetrics,
    preset,
    showAll,
    showInvalidated,
    setShowInvalidated,
    alignment,
    occurrence,
    viewMode,
    units,
    columns,
  } = params;

  const [addRunsOpen, setAddRunsOpen] = useState<boolean | null>(null);
  const [gasMetric, setGasMetric] = useState('none');
  const [showMembers, setShowMembers] = useState(false);
  const overlayChoice = useState<readonly string[] | null>(null);
  const [tableCode, setTableCode] = useState<string | null>();
  const [recent, setRecent] = useState<readonly RecentCohort[]>([]);

  const library = useRunLibrary();

  const runSlots = useRunColorSlots(selectedRunIds);
  const slotColor = useSlotColor();

  const cohortData = useCohortPanels({
    runIds: selectedRunIds,
    group,
    spread,
    showMembers,
    selectedMetrics,
    preset,
    showAll,
    alignment,
    occurrence,
    units,
    runSlots,
    runCache: library.cache,
    showInvalidated,
    onAlignmentFallback: params.setAlignment,
    snapshot: params.snapshot,
    columns,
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
    limitError,
    fallbackNotice,
    reload,
    runsById,
    runNames,
    failedRunIds,
    cohort,
    treatments,
    experimentId,
    panels,
    xDomain,
    eventBands,
    events,
    exclusions,
    diagnostics,
    emptyResult,
    axisMode,
    metricsLoading,
    metricsError,
    reloadMetrics,
  } = cohortData;
  const highlight = useRunHighlight(
    treatments.length
      ? treatments.map(({ id }) => id)
      : group === 'treatment' && loading
        ? null
        : selectedRunIds
  );
  const appliedKind = comparison?.event_alignment?.event_kind ?? null;

  const summaryColumns = useMemo(
    () => (columns.length > 0 ? columns : defaultSummaryColumns(plottedCodes)),
    [columns, plottedCodes]
  );
  const showSummary =
    group === 'run' &&
    (panels.length > 0 ||
      Boolean(comparison?.at_time_results?.length) ||
      (!loading &&
        !metricsLoading &&
        !error &&
        !limitError &&
        !metricsError &&
        columns.some((column) => !plottedCodes.includes(column.metricCode))));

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
        group: comparison.request.group_by,
        occurrence,
        openedAt: Date.now(),
        ...recentEntryRef.current,
      })
    );
  }, [comparison, selectedRunIds, selectedMetrics, preset, alignment, occurrence, scopeKey]);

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

  const { figure, exportCsv, exportBundle, exportLongCsv, exportSummaryCsv, exportError } =
    useCompareExports({
      panels,
      alignment: appliedKind ? eventAlignmentId(appliedKind) : alignment,
      cohortName,
      provenance,
      comparison,
      columns: summaryColumns,
      metrics: plottedMetrics,
      spread,
    });

  const restore = useCallback(
    (cohortEntry: RecentCohort) =>
      params.restore({
        selectedRunIds: cohortEntry.runIds,
        selectedMetrics: cohortEntry.metrics,
        // A stored preset the presets no longer recognise falls back to the default.
        preset: parseMetricPreset(cohortEntry.preset),
        alignment: cohortEntry.alignment,
        group: cohortEntry.group,
        occurrence: cohortEntry.occurrence,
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
      onExportSummaryCsv={group === 'treatment' && treatments.length ? exportSummaryCsv : undefined}
      onShare={share}
      exportDisabled={panels.length === 0}
      saveEvidence={
        <CompareSaveSelection
          runIds={selectedRunIds}
          comparison={comparison}
          panels={panels}
          alignment={alignment}
          runNames={runNames}
          xDomain={xDomain}
          showInvalidated={showInvalidated}
          units={units}
          eventBands={eventBands}
          loading={loading}
          metrics={plottedMetrics}
          columns={summaryColumns}
          spread={spread}
          viewMode={viewMode}
          showMembers={showMembers}
          overlayCodes={overlayChoice[0]}
        />
      }
    />
  );

  const retryFailed = () => {
    if (error) reload();
    if (metricsError) reloadMetrics();
  };

  const addRunsSheet = addRunsOpen !== null && (
    <AddRunsSheet
      open={addRunsOpen}
      onOpenChange={setAddRunsOpen}
      cohort={cohort}
      cap={comparisonRunLimit(group)}
      group={group}
      experimentId={experimentId}
      treatments={treatments}
      onApply={params.setRuns}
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
        {addRunsSheet}
      </div>
    );
  }

  return (
    <div className="min-w-0 px-4 py-5 lg:px-6 2xl:px-8">
      {header}

      <CompareCohortStrip
        cohort={cohort}
        treatments={treatments}
        params={params}
        slotColor={slotColor}
        highlight={highlight}
        onAddRuns={() => setAddRunsOpen(true)}
      />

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
          availableCodes={availableCodes}
          onPresetChange={params.setPreset}
          alignment={alignment}
          appliedKind={appliedKind}
          occurrence={occurrence}
          events={events}
          onAlignmentChange={params.setAlignment}
          units={units}
          onUnitsChange={params.setUnits}
          viewMode={viewMode}
          onViewModeChange={params.setViewMode}
          group={group}
          runCount={selectedRunIds.length}
          onGroupChange={params.setGroup}
          spread={spread}
          onSpreadChange={params.setSpread}
          showMembers={showMembers}
          onShowMembersChange={setShowMembers}
        />
      </div>

      {group === 'run' && (
        <div className="mt-3">
          <Select value={gasMetric} onValueChange={setGasMetric}>
            <SelectTrigger size="compact" aria-label="Off-gas series">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="none">Off-gas series</SelectItem>
              <SelectItem value="vessel_our">OUR (whole vessel)</SelectItem>
              <SelectItem value="vessel_cer">CER (whole vessel)</SelectItem>
              <SelectItem value="our">OUR (volume-normalized)</SelectItem>
              <SelectItem value="cer">CER (volume-normalized)</SelectItem>
              <SelectItem value="rq">RQ</SelectItem>
              <SelectItem value="o2_uptake_total">Cumulative O₂ uptake</SelectItem>
              <SelectItem value="co2_release_total">Cumulative CO₂ release</SelectItem>
              <SelectItem value="oxygen_transfer_capacity">
                {GAS_METRICS.oxygen_transfer_capacity}
              </SelectItem>
              <SelectItem value="kla">{GAS_METRICS.kla}</SelectItem>
            </SelectContent>
          </Select>
        </div>
      )}
      {group === 'run' && gasMetric !== 'none' && (
        <CompareGasSeries
          runIds={selectedRunIds}
          revisions={runsById}
          cohort={cohort}
          metric={gasMetric}
          slotColor={slotColor}
          highlightRunId={highlight.runId}
        />
      )}

      {shareError && <output className="mt-2 block text-sm text-destructive">{shareError}</output>}
      {exportError && (
        <output className="mt-2 block text-sm text-destructive">{exportError}</output>
      )}

      <div className="mt-4">
        {comparison && (error || metricsError) && (
          <div className="mb-3" data-testid="comparison-refresh-error">
            <LoadError
              error={error ? withRunNames(error, runNames) : metricsError}
              onRetry={retryFailed}
            />
          </div>
        )}
        {limitError ? (
          <Alert variant="error">
            <AlertDescription>{limitError}</AlertDescription>
          </Alert>
        ) : (metricsError || error) && !comparison ? (
          <LoadError
            error={metricsError ?? (error ? withRunNames(error, runNames) : null)}
            onRetry={retryFailed}
          />
        ) : (loading || metricsLoading) && !comparison ? (
          <CompareSkeleton panelCount={plottedCodes.length > 0 ? plottedCodes.length : undefined} />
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
            overlayNotes={figure.overlayNotes}
            panels={panels}
            cohortRunCount={treatments.length || selectedRunIds.length}
            group={group}
            xDomain={xDomain}
            xMode={axisMode}
            clockOriginMs={axisMode === 'clock' ? 0 : null}
            eventBands={eventBands}
            slotColor={slotColor}
            highlightRunId={highlight.runId}
            choice={overlayChoice}
          />
        ) : (
          <CohortPanelGrid
            panels={panels}
            cohortRunCount={treatments.length || selectedRunIds.length}
            group={group}
            groupId="compare-cohort"
            xDomain={xDomain}
            xMode={axisMode}
            clockOriginMs={axisMode === 'clock' ? 0 : null}
            eventBands={eventBands}
            units={units}
            slotColor={slotColor}
            highlightRunId={highlight.runId}
            figure={figure}
            onExportCsv={exportCsv}
            onViewAsTable={setTableCode}
          />
        )}
      </div>

      {showInvalidated && (
        <p role="status" className="my-2 text-xs text-warning">
          Diagnostic mode includes invalidated data. Bad points are marked and included in exports.
        </p>
      )}
      {comparison && (
        <div className="space-y-2">
          <EligibilityExclusionNotice
            exclusions={comparison.eligibility_exclusions}
            runNames={runNames}
          />
          <QualityExclusionNotice exclusions={comparison.quality_exclusions} runNames={runNames} />
        </div>
      )}

      {xDomain && panels.length > 0 && (
        <CompareAxisNote
          exclusions={exclusions}
          eventAnchor={comparison?.event_alignment?.label ?? appliedKind}
          runNames={runNames}
          diagnostics={diagnostics}
          cappedOut={cappedOut}
        />
      )}

      {group === 'treatment' && comparison && treatments.length > 0 && (
        <TreatmentSummaryTable
          comparison={comparison}
          panels={panels}
          metrics={plottedMetrics}
          columns={summaryColumns}
          onColumnsChange={params.setColumns}
          spread={spread}
        />
      )}
      {showSummary && (
        <div className="mt-4">
          <CohortSummaryTable
            cohort={cohort}
            runsById={runsById}
            panels={panels}
            metricOptions={metrics}
            plottedMetrics={plottedMetrics}
            atTimeResults={comparison?.at_time_results}
            anchorEvent={anchorEventName(comparison)}
            loading={loading}
            columns={summaryColumns}
            onColumnsChange={params.setColumns}
            slotColor={slotColor}
            failedRunIds={failedRunIds}
            seriesCounts={comparison ? comparisonSeriesCounts(comparison) : new Map()}
          />
        </div>
      )}

      {addRunsSheet}
      {tableCode !== undefined && (
        <CohortTableSheet
          panel={panels.find((panel) => panel.code === tableCode) ?? null}
          xMode={axisMode}
          spread={spread}
          clockOriginMs={axisMode === 'clock' ? 0 : null}
          onOpenChange={(open) => !open && setTableCode(null)}
        />
      )}
    </div>
  );
}
