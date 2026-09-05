'use client';

import { QualityExclusionNotice } from '@/components/charts/quality-exclusion-notice';

import { IconChartLine, IconRefresh } from '@tabler/icons-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ChartWindow } from '@/components/charts/chart-window';
import { runEventMarkers } from '@/components/charts/run-event-markers';
import { EmptyState } from '@/components/empty-state';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { DataTabControls } from '@/features/runs/components/data-tab-controls';
import { DataTabSkeleton } from '@/features/runs/components/data-tab-skeleton';
import { MetricChipBar } from '@/features/runs/components/metric-chip-bar';
import {
  MetricPanelGrid,
  type MetricPanelSpec,
} from '@/features/runs/components/metric-panel-grid';
import { MetricTableSheet } from '@/features/runs/components/metric-table-sheet';
import { RunDataEmptyState } from '@/features/runs/components/run-data-empty-state';
import { RunOverlayChart } from '@/features/runs/components/run-overlay-chart';
import { UnitResolutionNotice } from '@/features/runs/components/unit-resolution-notice';
import { useMetricsCatalog } from '@/features/runs/hooks/use-metrics-catalog';
import { overlayIsIncomplete, useRunData } from '@/features/runs/hooks/use-run-data';
import { useRunPhases } from '@/features/runs/hooks/use-run-phases';
import { useRunPlotParams } from '@/features/runs/hooks/use-run-plot-params';
import {
  defaultSelection,
  MAX_PLOTTED_METRICS,
  presetForSelection,
} from '@/features/runs/lib/metric-presets';
import {
  DEFAULT_RUN_DATA_MAX_POINTS,
  DIAGNOSTIC_QUALITY_PARAM,
  type RunDataSelection,
} from '@/features/runs/lib/run-data-query';
import {
  assayPointsByMetric,
  formatHourRange,
  panelFootnote,
  plottableMetrics,
  productionBand,
  sharedXDomain,
  variableChartSeries,
  variableFlaggedPoints,
  variablePoints,
} from '@/features/runs/lib/run-panel-data';
import { useChartTheme } from '@/lib/chart-theme';
import { isChunkLoadError, logError } from '@/lib/error-utils';
import { formatUnitSymbol } from '@/lib/units';
import { temporalToleranceHours } from '@/lib/temporal-nearest';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { RunEventSummary } from '@/lib/validation/runs.schema';

interface DataTabProps {
  runId: string;
  dataRevision: DataRevision;
  events?: readonly RunEventSummary[];
  onDataRevisionObserved?: (dataRevision: DataRevision) => void;
}

export function DataTab({
  runId,
  dataRevision,
  events,
  onDataRevisionObserved,
}: DataTabProps) {
  const theme = useChartTheme();
  const [selection, setSelection] = useState<Omit<RunDataSelection, 'rev'>>({});
  const [showInvalidated, setShowInvalidated] = useState(false);
  const [visibleWindow, setVisibleWindow] = useState<ChartWindow | null>(null);
  // Derived, not stored in `selection`: an effect that writes it back leaves the first
  // render after a toggle holding the previous quality, which reads the wrong cache entry.
  const read = useMemo(
    () => ({
      ...selection,
      quality: showInvalidated ? DIAGNOSTIC_QUALITY_PARAM : undefined,
    }),
    [selection, showInvalidated]
  );
  const { data, availableVariables, overlay, loading, refreshing, error, reload } = useRunData(
    runId,
    dataRevision,
    read,
    onDataRevisionObserved
  );
  const catalog = useMetricsCatalog();
  const phases = useRunPhases(runId);
  const plot = useRunPlotParams(runId);
  const [exportError, setExportError] = useState<string | null>(null);
  const [tableSlot, setTableSlot] = useState<number | null>(null);

  useEffect(() => {
    setSelection({});
    setShowInvalidated(false);
    setVisibleWindow(null);
  }, [runId]);

  const metrics = useMemo(() => {
    // A metric with no good or suspect point is absent from every default read, so the
    // diagnostic read is the only response that ever names it.
    const known = [...availableVariables];
    const seen = new Set(known.map((variable) => variable.series_id));
    for (const variable of data?.variables ?? []) {
      if (!seen.has(variable.series_id)) known.push(variable);
    }
    return plottableMetrics(known, catalog.data);
  }, [availableVariables, data, catalog.data]);
  const availableCodes = useMemo(() => metrics.map((metric) => metric.code), [metrics]);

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
  // only what the reader selected.
  useEffect(() => {
    const nextMetrics =
      selectedCodes.length > 0
        ? ([selectedCodes[0], ...selectedCodes.slice(1)] as [string, ...string[]])
        : undefined;
    setSelection((current) => {
      const currentKey = current.metrics?.join('\u0000') ?? '';
      const nextKey = nextMetrics?.join('\u0000') ?? '';
      return currentKey === nextKey ? current : { ...current, metrics: nextMetrics };
    });
  }, [selectedCodes]);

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

  const originMs = useMemo(() => {
    if (!data?.origin_ts_utc) return null;
    const parsed = Date.parse(data.origin_ts_utc);
    return Number.isFinite(parsed) ? parsed : null;
  }, [data?.origin_ts_utc]);

  const assayOverlay = useMemo(
    () => assayPointsByMetric(overlay.results, overlay.samples, (data?.variables ?? []).map((variable) => ({ code: variable.variable_name, unit: variable.unit ?? null })), originMs),
    [overlay.results, overlay.samples, data, originMs]
  );

  const slotColor = useCallback(
    (slot: number) => theme.series[slot % theme.series.length],
    [theme]
  );

  const markers = useMemo(
    () => (data ? runEventMarkers(data, events) : []),
    [data, events]
  );

  const band = useMemo(() => productionBand(phases, originMs), [phases, originMs]);

  // Memoised: a fresh tuple each render would rebuild every ECharts option under the cursor.
  const domain = useMemo(
    () => visibleWindow ?? (data ? sharedXDomain(data) : null),
    [data, visibleWindow]
  );

  const panels: MetricPanelSpec[] = useMemo(() => {
    if (!data) return [];
    return selectedMetrics.flatMap((metric) => {
      const matching = data.variables.filter((entry) => entry.variable_name === metric.code);
      return (matching.length ? matching : [undefined]).map((variable) => {
      const points = variable ? variablePoints(variable) : [];
      const chartSeries = variable
        ? variableChartSeries(variable)
        : { points: [], gapSpans: [] };
      const unit = variable?.unit ?? metric.unit;
      const assays = (assayOverlay.pointsByMetric.get(metric.code) ?? []).filter(
        (point) => formatUnitSymbol(point.unit) === formatUnitSymbol(unit)
      );
      const toleranceHours = variable
        ? temporalToleranceHours({
            medianIntervalHours: variable.median_interval_hours,
            downsampled: variable.downsampled ?? false,
            hours: variable.times,
            maxPoints: selection.max_points ?? DEFAULT_RUN_DATA_MAX_POINTS,
          })
        : 0;
      return {
        code: variable?.series_id ?? metric.code,
        name: metric.name,
        unit,
        points,
        qualities: variable ? [...variable.qualities] : [],
        chartPoints: chartSeries.points,
        gapSpans: chartSeries.gapSpans,
        assayPoints: assays,
        flaggedPoints: variable ? variableFlaggedPoints(variable) : [],
        toleranceHours,
        footnote: panelFootnote(variable, assays.length),
      };
      });
    });
  }, [data, selectedMetrics, assayOverlay, selection.max_points]);

  const exportPanel = useCallback(
    async (slot: number) => {
      const panel = panels[slot];
      if (!panel || !domain) return;
      try {
        setExportError(null);
        // Dynamic import: the export module pulls in ECharts, and a static import would put it
        // back in the page chunk.
        const { exportMetricPanelChart } = await import('@/components/charts/export-run-chart');
        exportMetricPanelChart({
          runName: data?.run_name ?? runId,
          chart: {
            metricName: panel.name,
            unit: panel.unit,
            points: panel.chartPoints,
            gapSpans: panel.gapSpans,
            assayPoints: panel.assayPoints,
            flaggedPoints: panel.flaggedPoints,
            events: markers,
            productionBand: band,
            xDomain: domain,
            xMode: plot.xMode,
            clockOriginMs: originMs,
            slot,
          },
        });
      } catch (err) {
        logError(err, { runId, metric: panel.code, operation: 'exportPanel' });
        // The chunk URL is hashed and a deploy has replaced it, so "try again" cannot work.
        setExportError(
          isChunkLoadError(err)
            ? 'The export tools could not be loaded. Reload the page and try again.'
            : 'The panel could not be exported. Try again; if it keeps failing, reload the page.'
        );
      }
    },
    [panels, data, domain, runId, markers, band, plot.xMode, originMs]
  );

  if (loading) return <DataTabSkeleton />;
  if (error && !data) {
    return (
      <div className="flex flex-col items-center justify-center py-8 text-center">
        <p className="text-destructive mb-4">{error}</p>
        <Button variant="outline" onClick={reload}>
          Retry
        </Button>
      </div>
    );
  }
  if (!data) {
    return (
      <div className="flex items-center justify-center py-16 text-muted-foreground">
        No data available for this run.
      </div>
    );
  }

  const overlayVariables = selectedCodes.flatMap((code) => {
    return data.variables.filter((entry) => entry.variable_name === code);
  });
  const flagged = panels.some(
    (panel) =>
      panel.flaggedPoints.length > 0 ||
      panel.assayPoints.some((point) => point.quality !== 'good')
  );
  const invalidatedDrawn = panels.some((panel) =>
    panel.flaggedPoints.some((point) => point.quality === 'bad')
  );
  const diagnostic = data.quality_filter.includes('bad');
  const plotted = domain !== null && panels.length > 0;
  const gridNotes = plotted && plot.layoutMode === 'panels';
  // Both layouts draw the hollow markers, so both need the note that reads them.
  const flagNote = plotted && flagged;

  return (
    <FeatureErrorBoundary featureName="Chart">
      <div className="min-w-0 space-y-3">
        {error && data && (
          <Alert variant="error" className="px-3 py-2">
            <AlertDescription className="flex items-center gap-2">
              <span>
                The requested chart window could not be refreshed. The last data is still shown.
              </span>
              <Button variant="outline" size="sm" className="ml-auto" onClick={reload}>
                Retry
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {diagnostic && (
          <Alert variant="warning" className="px-3 py-2" data-testid="diagnostic-quality-banner">
            <AlertDescription className="block">
              Diagnostic view: points curation marked invalid are plotted. They are excluded from
              every default plot, table and calculation.
            </AlertDescription>
          </Alert>
        )}
        {overlayIsIncomplete(overlay) && (
          <Alert variant="warning" className="px-3 py-2">
            <AlertDescription className="block">
              The assay overlay is incomplete.
              {overlay.resultsUnavailable && ' Assay results could not be loaded.'}
              {overlay.samplesUnavailable && ' Samples could not be loaded.'}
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
        />

        <MetricChipBar
          metrics={metrics}
          selected={selectedMetrics}
          slotColor={slotColor}
          onChange={plot.setMetrics}
        />

        <DataTabControls
          preset={presetForSelection(selectedCodes, availableCodes)}
          onPresetChange={plot.setPreset}
          metricCount={metrics.length}
          showAll={plot.showAll}
          onShowAllChange={plot.setShowAll}
          showInvalidated={showInvalidated}
          onShowInvalidatedChange={setShowInvalidated}
          xMode={plot.xMode}
          onXModeChange={plot.setXMode}
          clockAvailable={originMs !== null}
          layoutMode={plot.layoutMode}
          onLayoutModeChange={plot.setLayoutMode}
        />

        {(refreshing || visibleWindow) && (
          <div className="flex min-h-7 items-center gap-2 text-xs text-muted-foreground">
            {refreshing && (
              <output className="inline-flex items-center gap-1.5" aria-live="polite">
                <IconRefresh aria-hidden="true" className="size-3.5 animate-spin" />
                Updating the visible window…
              </output>
            )}
            <span className="flex-1" />
            {visibleWindow && (
              <Button variant="ghost" size="sm" onClick={() => setVisibleWindow(null)}>
                Reset zoom
              </Button>
            )}
          </div>
        )}

        <QualityExclusionNotice exclusions={data.quality_exclusions} />

        {exportError && <output className="block text-sm text-destructive">{exportError}</output>}

        {domain === null ? (
          <RunDataEmptyState runId={runId} hasVariables={data.variables.length > 0} />
        ) : panels.length === 0 ? (
          <EmptyState
            className="rounded-lg border border-dashed bg-card"
            icon={IconChartLine}
            title="No metrics selected"
            description="Add a metric from the chip bar above to plot it."
            data-testid="no-metrics-empty-state"
          />
        ) : plot.layoutMode === 'overlay' ? (
          <RunOverlayChart
            data={data}
            variables={overlayVariables}
            assayResults={overlay.results}
            samples={overlay.samples}
            events={events}
            slotColor={slotColor}
            onZoomChange={setVisibleWindow}
          />
        ) : (
          <MetricPanelGrid
            panels={panels}
            groupId={`run-panels-${runId}`}
            xDomain={domain}
            xMode={plot.xMode}
            clockOriginMs={originMs}
            events={markers}
            productionBand={band}
            slotColor={slotColor}
            onExportPanel={(slot) => void exportPanel(slot)}
            onViewAsTable={setTableSlot}
            onZoomChange={setVisibleWindow}
          />
        )}

        {(gridNotes || flagNote || cappedOut > 0) && (
          <p className="flex flex-wrap gap-x-2 text-xs text-muted-foreground">
            {gridNotes && domain && (
              <>
                <span>
                  Shared x-axis: elapsed hours from inoculation{' '}
                  <span className="font-mono tabular-nums">{formatHourRange(domain)}</span>.
                </span>
                {band && (
                  <span>
                    Band: production{' '}
                    <span className="font-mono tabular-nums">
                      {formatHourRange([band.from, band.to])}
                    </span>
                    .
                  </span>
                )}
                {markers.length > 0 && <span>Orange rules mark run events.</span>}
              </>
            )}
            {flagNote && (
              <span data-testid="flag-marker-note">
                {invalidatedDrawn
                  ? 'Hollow circles are suspect points, hollow diamonds invalidated ones; the hover card and the table name each one.'
                  : 'Hollow markers are points whose quality is not good; the hover card and the table name each one.'}
              </span>
            )}
            {cappedOut > 0 && (
              <span data-testid="metric-cap-note">
                Plotting the first{' '}
                <span className="font-mono tabular-nums">{MAX_PLOTTED_METRICS}</span> metrics;{' '}
                <span className="font-mono tabular-nums">{cappedOut}</span>{' '}
                {cappedOut === 1 ? 'is' : 'are'} not plotted — remove a chip and use Add metric to
                swap one in.
              </span>
            )}
          </p>
        )}
        <MetricTableSheet
          panel={tableSlot === null ? null : (panels[tableSlot] ?? null)}
          clockOriginMs={originMs}
          onOpenChange={(open) => !open && setTableSlot(null)}
        />
      </div>
    </FeatureErrorBoundary>
  );
}
