import { IconChartLine, IconLoader2, IconRefresh } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ChartWindow } from '@/components/charts/chart-window';
import { EligibilityExclusionNotice } from '@/components/charts/eligibility-exclusion-notice';
import { MetricChipBar } from '@/components/charts/metric-chip-bar';
import { QualityExclusionNotice } from '@/components/charts/quality-exclusion-notice';
import { runEventMarkers } from '@/components/charts/run-event-markers';
import { EmptyState } from '@/components/empty-state';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { LoadError } from '@/components/load-error';
import { StatusUnavailable } from '@/components/status-unavailable';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { StatusMetaBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTabControls } from '@/features/runs/components/data-tab-controls';
import { DataTabSkeleton } from '@/features/runs/components/data-tab-skeleton';
import {
  MetricPanelGrid,
  type MetricPanelSpec,
} from '@/features/runs/components/metric-panel-grid';
import { MetricTableSheet } from '@/features/runs/components/metric-table-sheet';
import { RunDataEmptyState } from '@/features/runs/components/run-data-empty-state';
import {
  UnavailableMetricChip,
  UnavailableMetricsNotice,
  unavailableMetrics,
} from '@/features/runs/components/unavailable-metrics';
import { UnitResolutionNotice } from '@/features/runs/components/unit-resolution-notice';
import { useActiveRunIngestion } from '@/features/runs/hooks/use-active-run-ingestion';
import { overlayIsIncomplete, useRunData } from '@/features/runs/hooks/use-run-data';
import { useRunPlotParams } from '@/features/runs/hooks/use-run-plot-params';
import {
  buildRunMetricPanels,
  formatHourRange,
  plottableMetrics,
  productionBand,
  runPanelGroups,
} from '@/features/runs/lib/run-panel-data';
import { useMetricNamesByCode, useSelectedMetrics } from '@/hooks/use-metric-search';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { assaySeriesForSnapshot } from '@/lib/assay-overlay';
import { useSlotColor } from '@/lib/chart-theme';
import { pluralize } from '@/lib/count-label';
import { dynamic } from '@/lib/dynamic';
import { formatCount } from '@/lib/format-number';
import { defaultSelection, MAX_PLOTTED_METRICS, presetForSelection } from '@/lib/metric-presets';
import {
  DEFAULT_RUN_DATA_MAX_POINTS,
  DIAGNOSTIC_QUALITY_PARAM,
  type RunDataSelection,
} from '@/lib/run-data-query';
import {
  seriesCanUseRunAnnotations,
  seriesClockOriginMs,
  seriesColorSlots,
} from '@/lib/series-identity';
import { processStatusMeta } from '@/lib/status';
import type { DataRevision } from '@/lib/validation/common.schema';
import { EndpointTable } from './endpoint-table';
import { readingInspector } from './reading-inspector';
import { ReportedNotice } from './reported-notice';

const RunOverlayChart = dynamic(
  () => import('./run-overlay-chart').then((module) => module.RunOverlayChart),
  { loading: () => <DataTabSkeleton /> }
);

const RunGasPanels = dynamic(
  () => import('./run-gas-panels').then((module) => module.RunGasPanels),
  { loading: () => <></> }
);

interface DataTabProps {
  draft?: boolean;
  runId: string;
  dataRevision: DataRevision;
  hasGasSource: RunDetail['has_gas_source'];
  runName: string;
  catalogFingerprint: string;
  serverRelease?: string | null;
  onDataRevisionObserved?: (dataRevision?: DataRevision, catalogFingerprint?: string) => void;
}

export function DataTab({
  draft = false,
  runId,
  dataRevision,
  hasGasSource,
  runName,
  catalogFingerprint,
  serverRelease,
  onDataRevisionObserved,
}: DataTabProps) {
  const plot = useRunPlotParams();
  const { pointHour, showInvalidated } = plot;
  const focusedMetric = pointHour === null ? undefined : plot.metrics?.[0];
  const focusedWindow = useMemo<ChartWindow | null>(
    () => (pointHour === null ? null : [pointHour - 0.5, pointHour + 0.5]),
    [pointHour]
  );
  const [selection, setSelection] = useState<Omit<RunDataSelection, 'rev'>>({});
  const [zoom, setZoom] = useState<{ domain: ChartWindow; window: ChartWindow | null } | null>(
    null
  );
  const visibleWindow = zoom?.window ?? null;
  const [previousRunId, setPreviousRunId] = useState(runId);
  if (previousRunId !== runId) {
    setPreviousRunId(runId);
    setSelection({});
    setZoom(null);
  }
  // Derived, not stored in `selection`: an effect that writes it back leaves the first
  // render after a toggle holding the previous quality, which reads the wrong cache entry.
  const read = useMemo<Omit<RunDataSelection, 'rev'>>(
    () => ({
      ...selection,
      metrics: focusedMetric === undefined ? selection.metrics : [focusedMetric],
      start_hours: focusedWindow?.[0] ?? selection.start_hours,
      end_hours: focusedWindow?.[1] ?? selection.end_hours,
      catalog: catalogFingerprint,
      release: serverRelease ?? undefined,
      quality: showInvalidated ? DIAGNOSTIC_QUALITY_PARAM : undefined,
    }),
    [selection, focusedMetric, focusedWindow, showInvalidated, catalogFingerprint, serverRelease]
  );
  const {
    data,
    availableVariables,
    availableExclusions,
    availableAssayExclusions,
    availableAssays,
    overlay,
    loading,
    refreshing,
    error,
    reload,
  } = useRunData(runId, dataRevision, read, onDataRevisionObserved);
  const { data: withheldMetrics } = useSelectedMetrics(
    availableExclusions.flatMap((entry) =>
      entry.ineligibility_reason === 'unit_evidence_unreviewed' && entry.measurement_type_id
        ? [entry.measurement_type_id]
        : []
    )
  );
  const unclassified = withheldMetrics.filter(
    (metric) => !metric.quantity_kind && !metric.default_unit_id
  );
  const mappingExclusions = availableExclusions.filter(
    (entry) =>
      entry.ineligibility_reason !== 'unit_evidence_unreviewed' ||
      !unclassified.some((metric) => metric.id === entry.measurement_type_id)
  );
  const ingestion = useActiveRunIngestion(runId, () => onDataRevisionObserved?.());
  const phases = data?.phases;
  const events = data?.events;
  const [tableSlot, setTableSlot] = useState<number | null>(null);

  const metrics = useMemo(() => {
    // A metric with no good or suspect point is absent from every default read, so the
    // diagnostic read is the only response that ever names it.
    const known = [...availableVariables];
    const seen = new Set(known.map((variable) => variable.series_id));
    for (const variable of data?.variables ?? []) {
      if (!seen.has(variable.series_id)) known.push(variable);
    }
    return plottableMetrics(known, data?.metric_definitions, [
      ...availableAssays,
      ...overlay.results,
    ]);
  }, [availableVariables, availableAssays, overlay.results, data]);
  const availableCodes = useMemo(() => metrics.map((metric) => metric.code), [metrics]);
  const missingCodes = useMemo(
    () => (plot.metrics ?? []).filter((code) => !availableCodes.includes(code)),
    [plot.metrics, availableCodes]
  );
  const missingNames = useMetricNamesByCode(missingCodes);

  const unavailable = useMemo(
    () =>
      unavailableMetrics(missingCodes, missingNames, availableExclusions, availableAssayExclusions),
    [missingCodes, missingNames, availableExclusions, availableAssayExclusions]
  );

  const requestedCodes = useMemo(() => {
    if (plot.metrics !== null) {
      return plot.metrics.filter((code) => availableCodes.includes(code));
    }
    if (plot.showAll) return availableCodes;
    return defaultSelection(plot.preset, availableCodes);
  }, [plot.metrics, plot.showAll, plot.preset, availableCodes]);

  // The cap applies to `?metrics=` too: seventeen codes in a shared link drew seventeen panels.
  const selectedCodes = useMemo(
    () => requestedCodes.slice(0, MAX_PLOTTED_METRICS),
    [requestedCodes]
  );

  // After the initial all-metric read has found the run's metrics, every later read names
  // only what the reader selected. Unplottable requested metrics stay in the read so its
  // withheld counts still name them.
  useEffect(() => {
    const readCodes = [...selectedCodes, ...unavailable.map((metric) => metric.code)];
    const nextMetrics =
      readCodes.length > 0
        ? ([readCodes[0], ...readCodes.slice(1)] as [string, ...string[]])
        : undefined;
    setSelection((current) => {
      const currentKey = current.metrics?.join('\u0000') ?? '';
      const nextKey = nextMetrics?.join('\u0000') ?? '';
      return currentKey === nextKey ? current : { ...current, metrics: nextMetrics };
    });
  }, [selectedCodes, unavailable]);

  // A wheel gesture emits dozens of linked-panel events: the last wins after a quiet period,
  // and changing the TanStack key aborts the in-flight read.
  useEffect(() => {
    const timeout = window.setTimeout(() => {
      setSelection((current) => ({
        ...current,
        start_hours: visibleWindow?.[0],
        end_hours: visibleWindow?.[1],
      }));
    }, 250);
    return () => window.clearTimeout(timeout);
  }, [visibleWindow]);
  const cappedOut = requestedCodes.length - selectedCodes.length;

  const selectedMetrics = useMemo(
    () =>
      selectedCodes.flatMap((code) => {
        const metric = metrics.find((entry) => entry.code === code);
        return metric ? [metric] : [];
      }),
    [selectedCodes, metrics]
  );

  const origin = data?.origin_ts_utc;
  const originMs = useMemo(() => {
    if (!origin) return null;
    const parsed = Date.parse(origin);
    return Number.isFinite(parsed) ? parsed : null;
  }, [origin]);

  const assayOverlay = useMemo(
    () => assaySeriesForSnapshot(overlay.results, overlay.samples),
    [overlay.results, overlay.samples]
  );

  const slotColor = useSlotColor();

  const markers = useMemo(() => (data ? runEventMarkers(data, events) : []), [data, events]);

  const band = useMemo(() => productionBand(phases, originMs), [phases, originMs]);

  const panels: MetricPanelSpec[] = useMemo(
    () =>
      data
        ? buildRunMetricPanels(
            data,
            selectedCodes,
            assayOverlay,
            selection.max_points ?? DEFAULT_RUN_DATA_MAX_POINTS
          )
        : [],
    [data, selectedCodes, assayOverlay, selection.max_points]
  );
  const groups = useMemo(() => runPanelGroups(panels), [panels]);
  const colorSlots = useMemo(
    () =>
      seriesColorSlots(panels.map((panel) => ({ key: panel.code, metricCode: panel.metricCode }))),
    [panels]
  );
  const metricSwatch = useCallback(
    (code: string) => {
      const slot = colorSlots.metric.get(code);
      return slot === undefined ? undefined : slotColor(slot);
    },
    [colorSlots, slotColor]
  );
  const domain = groups.find((group) => group.domain)?.domain ?? null;
  // A windowed response has shorter series. Keep the original axis so a drag can leave it.
  const onZoomChange =
    groups.length === 1 && pointHour === null && domain
      ? (window: ChartWindow | null) =>
          setZoom((current) => ({ domain: current?.domain ?? domain, window }))
      : undefined;
  // A reset can be followed by another zoom before the debounced full read returns.
  if (zoom && !visibleWindow && selection.start_hours === undefined && !refreshing && !error) {
    setZoom(null);
  }
  const overlayVariables = useMemo(
    () =>
      selectedCodes.flatMap(
        (code) => data?.variables.filter((entry) => entry.variable_name === code) ?? []
      ),
    [selectedCodes, data]
  );
  const overlayResults = useMemo(
    () => overlay.results.filter((result) => selectedCodes.includes(result.metric_code)),
    [overlay.results, selectedCodes]
  );
  const groupDomains = useMemo(
    () =>
      new Map(
        groups.flatMap((group) => {
          const shown: ChartWindow | null =
            group.domain && focusedWindow
              ? focusedWindow
              : groups.length === 1 && visibleWindow
                ? visibleWindow
                : group.domain;
          return shown ? [[group.key, shown] as const] : [];
        })
      ),
    [groups, focusedWindow, visibleWindow]
  );
  const clockAvailable =
    panels.length > 0 && panels.every((panel) => seriesClockOriginMs(panel.descriptor) !== null);
  useEffect(() => {
    if (groups.length > 1) setZoom(null);
  }, [groups.length]);

  if (loading) return <DataTabSkeleton />;
  if (error && !data) return <LoadError error={error} onRetry={reload} />;
  if (!data) {
    return (
      <div className="flex items-center justify-center py-16 text-muted-foreground">
        No data available for this run.
      </div>
    );
  }

  const unresolvedUnits = data.warnings.some((warning) => warning.code === 'unit_unresolved');
  const flagged = panels.some(
    (panel) =>
      panel.flaggedPoints.length > 0 ||
      panel.assayPoints.some((point) => !point.censoring && point.quality !== 'good')
  );
  const invalidatedDrawn = panels.some((panel) =>
    panel.flaggedPoints.some((point) => point.quality === 'bad')
  );
  const diagnostic = data.quality_filter.includes('bad');
  const plotted = domain !== null && panels.length > 0;
  const gridNotes = plotted && plot.layoutMode === 'panels';
  // Both layouts draw the hollow markers, so both need the note that reads them.
  const flagNote = plotted && flagged;
  const censoredNote =
    plotted && panels.some((panel) => panel.assayPoints.some((point) => point.censoring));

  return (
    <FeatureErrorBoundary featureName="Chart">
      <div className="min-w-0 space-y-3">
        {error && <LoadError error={error} onRetry={reload} />}
        {diagnostic && (
          <Alert variant="warning" size="compact" data-testid="diagnostic-quality-banner">
            <AlertDescription className="block">
              Diagnostic view: points curation marked invalid are plotted. They are excluded from
              every default plot, table and calculation.
            </AlertDescription>
          </Alert>
        )}
        {overlayIsIncomplete(overlay) && (
          <Alert variant="warning" size="compact">
            <AlertDescription className="block">
              The assay overlay is incomplete.
              {overlay.resultsTruncated &&
                ` Loaded ${overlay.results.length} of ${overlay.resultTotal} results.`}
              {overlay.samplesTruncated &&
                ` Loaded ${overlay.samples.length} of ${overlay.sampleTotal} samples.`}{' '}
              The remaining records are not plotted.
            </AlertDescription>
          </Alert>
        )}

        <UnitResolutionNotice
          warnings={data.warnings}
          excludedAssays={assayOverlay.excluded}
          displayedColumns={data.reported_variables?.flatMap((variable) => {
            const first = variable.observation_origins[0];
            return first?.kind === 'source_cell' ? [first.column_name] : [];
          })}
        />

        <MetricChipBar
          metrics={metrics}
          selected={selectedMetrics}
          swatchColor={metricSwatch}
          onChange={(codes) =>
            plot.setMetrics([
              ...codes,
              ...unavailable.map((metric) => metric.code).filter((code) => !codes.includes(code)),
            ])
          }
        >
          {unavailable.map((metric) => (
            <UnavailableMetricChip
              key={metric.code}
              metric={metric}
              onRemove={() =>
                plot.setMetrics((plot.metrics ?? []).filter((code) => code !== metric.code))
              }
            />
          ))}
        </MetricChipBar>
        <UnavailableMetricsNotice metrics={unavailable} />

        <DataTabControls
          preset={presetForSelection(selectedCodes, availableCodes)}
          availableCodes={availableCodes}
          onPresetChange={plot.setPreset}
          metricCount={metrics.length}
          showAll={plot.showAll}
          onShowAllChange={plot.setShowAll}
          showInvalidated={showInvalidated}
          onShowInvalidatedChange={plot.setShowInvalidated}
          xMode={plot.xMode}
          onXModeChange={plot.setXMode}
          clockAvailable={clockAvailable}
          layoutMode={plot.layoutMode}
          onLayoutModeChange={plot.setLayoutMode}
        />

        {(refreshing || visibleWindow || pointHour !== null) && (
          <div className="flex min-h-7 items-center gap-2 text-xs text-muted-foreground">
            {refreshing && (
              <output className="inline-flex items-center gap-1.5" aria-live="polite">
                <IconRefresh aria-hidden="true" className="size-3.5 animate-spin" />
                Updating the visible window…
              </output>
            )}
            <span className="flex-1" />
            {(visibleWindow || pointHour !== null) && (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  setZoom((current) => current && { ...current, window: null });
                  if (pointHour !== null) plot.clearPoint();
                }}
              >
                Reset zoom
              </Button>
            )}
          </div>
        )}

        <ReportedNotice data={data} runId={runId} />
        {unclassified.map((metric) => (
          <div key={metric.id} className="text-sm">
            Ask a platform admin to set the quantity kind or default unit for{' '}
            <Link
              className="underline underline-offset-4"
              to="/data-library/metrics"
              search={{ metric: metric.code }}
            >
              {metric.display_name} in Metrics
            </Link>
            , then reprocess the source.
          </div>
        ))}
        {(unresolvedUnits ||
          mappingExclusions.some((entry) => entry.ineligibility_reason.includes('unit'))) && (
          <Link
            className="text-sm underline underline-offset-4"
            to="/runs/$id"
            params={{ id: runId }}
            search={{ tab: 'mappings' }}
          >
            Review units in Mappings
          </Link>
        )}
        <EligibilityExclusionNotice
          exclusions={availableExclusions.filter(
            (entry) =>
              !data.reported_variables?.some(
                (v) =>
                  v.acquisition_id === entry.acquisition_id &&
                  v.display_only_reason === entry.ineligibility_reason
              )
          )}
        />
        <EligibilityExclusionNotice
          exclusions={data.assay_eligibility_exclusions.filter(
            (entry) =>
              !data.reported_assays?.some(
                (v) =>
                  v.acquisition_id === entry.acquisition_id &&
                  v.metric_code === entry.variable_name &&
                  v.display_only_reason === entry.ineligibility_reason
              )
          )}
          noun="assay observations"
        />
        <QualityExclusionNotice
          exclusions={[...data.quality_exclusions, ...data.assay_quality_exclusions]}
        />
        {data.assay_projection_count > 0 && (
          <p className="text-xs text-muted-foreground">
            {formatCount(data.assay_projection_count)} assay observations already appear as
            measurements and are not plotted twice.
          </p>
        )}

        {data.endpoints?.length ? (
          <EndpointTable readings={data.endpoints} truncated={data.endpoints_truncated} />
        ) : null}
        {selectedCodes.length === 0 && (availableCodes.length > 0 || unavailable.length > 0) ? (
          <EmptyState
            className="rounded-lg border border-dashed bg-card"
            icon={IconChartLine}
            title={unavailable.length > 0 ? 'No plottable metrics selected' : 'No metrics selected'}
            data-testid="no-metrics-empty-state"
          />
        ) : domain === null && ingestion.job ? (
          <EmptyState
            className="rounded-lg border border-dashed bg-card"
            icon={IconLoader2}
            title="Processing upload"
            data-testid="run-data-processing-state"
          >
            <StatusMetaBadge meta={processStatusMeta(ingestion.job.status)} />
            {ingestion.unreadable && (
              <div className="mt-3">
                <StatusUnavailable
                  error={ingestion.error}
                  retry={ingestion.recheck}
                  fetching={ingestion.rechecking}
                />
              </div>
            )}
          </EmptyState>
        ) : domain === null && data.endpoints?.length ? null : domain === null &&
          unclassified.length > 0 &&
          !unresolvedUnits &&
          mappingExclusions.length === 0 &&
          availableAssayExclusions.length === 0 ? (
          <EmptyState icon={IconChartLine} title="No readings available to plot" />
        ) : domain === null ? (
          <RunDataEmptyState
            draft={draft}
            failedJobId={ingestion.failedJobId}
            runId={runId}
            hasVariables={data.variables.length > 0}
            withheld={availableExclusions.length > 0 || availableAssayExclusions.length > 0}
          />
        ) : plot.layoutMode === 'overlay' ? (
          <RunOverlayChart
            runName={runName}
            data={data}
            variables={overlayVariables}
            assayResults={overlayResults}
            samples={overlay.samples}
            events={events}
            slotColor={slotColor}
            seriesSlots={colorSlots.series}
            onZoomChange={onZoomChange}
            zoom={zoom}
            logMetrics={plot.logMetrics}
            onMetricScaleChange={plot.setMetricScale}
            xDomains={groupDomains}
          />
        ) : (
          <div className="space-y-4">
            {groups.map(
              (group, groupIndex) =>
                group.domain && (
                  <section key={group.key} aria-label={group.label} className="space-y-2">
                    <MetricPanelGrid
                      panels={group.panels}
                      inspect={readingInspector(
                        [group.panels],
                        (panel) => plot.logMetrics.has(panel.metricCode),
                        groupDomains.get(group.key) ?? group.domain,
                        seriesCanUseRunAnnotations(group.descriptor) ? markers : []
                      )}
                      originLabel={groupIndex > 0 ? group.label : undefined}
                      groupId={`run-panels-${runId}-${group.key}`}
                      xDomain={zoom?.domain ?? groupDomains.get(group.key) ?? group.domain}
                      visibleWindow={onZoomChange ? visibleWindow : undefined}
                      xMode={
                        seriesClockOriginMs(group.descriptor) === null ? 'relative' : plot.xMode
                      }
                      clockOriginMs={seriesClockOriginMs(group.descriptor)}
                      events={seriesCanUseRunAnnotations(group.descriptor) ? markers : []}
                      productionBand={seriesCanUseRunAnnotations(group.descriptor) ? band : null}
                      slotColor={slotColor}
                      seriesSlots={colorSlots.series}
                      figure={{
                        name: runName,
                        exclusions: [
                          ...availableExclusions,
                          ...data.assay_eligibility_exclusions,
                          ...data.quality_exclusions,
                          ...data.assay_quality_exclusions,
                        ],
                        provenance: {
                          series_representation: data.series_representation,
                          input_revisions: [
                            { run_id: data.run_id, data_revision: data.data_revision },
                          ],
                          catalog_fingerprint: data.catalog_fingerprint,
                        },
                      }}
                      onViewAsTable={(slot) => setTableSlot(panels.indexOf(group.panels[slot]))}
                      onZoomChange={onZoomChange}
                      logMetrics={plot.logMetrics}
                      onMetricScaleChange={plot.setMetricScale}
                    />
                  </section>
                )
            )}
          </div>
        )}

        {hasGasSource && (
          <RunGasPanels
            runId={runId}
            dataRevision={dataRevision}
            variables={availableVariables}
            slotColor={slotColor}
          />
        )}

        {(gridNotes || flagNote || censoredNote || cappedOut > 0) && (
          <p className="flex flex-wrap gap-x-2 text-xs text-muted-foreground">
            {gridNotes && domain && (
              <>
                {band && groups.some((group) => seriesCanUseRunAnnotations(group.descriptor)) && (
                  <span>
                    Production band:{' '}
                    <span className="font-mono tabular-nums">
                      {formatHourRange([band.from, band.to])}
                    </span>
                  </span>
                )}
                {markers.length > 0 &&
                  groups.some((group) => seriesCanUseRunAnnotations(group.descriptor)) && (
                    <span>Orange rules: run events</span>
                  )}
              </>
            )}
            {flagNote && (
              <span data-testid="flag-marker-note">
                {invalidatedDrawn
                  ? 'Hollow circles are suspect points, hollow diamonds invalidated ones; the hover card and the table name each one.'
                  : 'Hollow markers are points whose quality is not good; the hover card and the table name each one.'}
              </span>
            )}
            {censoredNote && (
              <span data-testid="censored-marker-note">
                Hollow triangles are censored results, drawn at their bound.
              </span>
            )}
            {cappedOut > 0 && (
              <span data-testid="metric-cap-note">
                Plotting the first{' '}
                <span className="font-mono tabular-nums">{MAX_PLOTTED_METRICS}</span> metrics;{' '}
                <span className="font-mono tabular-nums">{cappedOut}</span>{' '}
                {pluralize(cappedOut, 'is', 'are')} not plotted — remove a chip and use Add metric
                to swap one in.
              </span>
            )}
          </p>
        )}
        <MetricTableSheet
          panel={tableSlot === null ? null : (panels[tableSlot] ?? null)}
          clockOriginMs={
            tableSlot === null || !panels[tableSlot]
              ? null
              : seriesClockOriginMs(panels[tableSlot].descriptor)
          }
          onOpenChange={(open) => !open && setTableSlot(null)}
        />
      </div>
    </FeatureErrorBoundary>
  );
}
