'use client';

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
import { useMetricsCatalog } from '@/features/runs/hooks/use-metrics-catalog';
import { overlayIsIncomplete, useRunData } from '@/features/runs/hooks/use-run-data';
import { useRunPhases } from '@/features/runs/hooks/use-run-phases';
import { useRunPlotParams } from '@/features/runs/hooks/use-run-plot-params';
import {
  defaultSelection,
  MAX_PLOTTED_METRICS,
  presetForSelection,
} from '@/features/runs/lib/metric-presets';
import type { RunDataSelection } from '@/features/runs/lib/run-data-query';
import {
  assayPointsByMetric,
  formatHourRange,
  panelFootnote,
  plottableMetrics,
  productionBand,
  sharedXDomain,
  variablePoints,
} from '@/features/runs/lib/run-panel-data';
import { useChartTheme } from '@/lib/chart-theme';
import { isChunkLoadError, logError } from '@/lib/error-utils';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { RunEventSummary } from '@/lib/validation/runs.schema';

interface DataTabProps {
  runId: string;
  dataRevision: DataRevision;
  /** The run's events; every panel draws them as rules on the shared time axis. */
  events?: readonly RunEventSummary[];
  /** The run's wall-clock start, which is what places an event on elapsed time. */
  runStartTsUtc?: string | null;
  /** Install a newer revision reported by a stale addressed read. */
  onDataRevisionObserved?: (dataRevision: DataRevision) => void;
}

/**
 * The run's measurements, as a grid of single-metric panels (#568).
 *
 * What it replaced drew every variable on one chart — up to 23 series over four stacked
 * y-axes with a paged legend — which is a picture of a run rather than a reading of one.
 * Here each metric gets its own axis and its own unit, the x domain is shared so the row
 * reads across, and the cursor and the zoom are linked so it reads as one figure.
 */
export function DataTab({
  runId,
  dataRevision,
  events,
  runStartTsUtc,
  onDataRevisionObserved,
}: DataTabProps) {
  const theme = useChartTheme();
  const [selection, setSelection] = useState<Omit<RunDataSelection, 'rev'>>({});
  const [visibleWindow, setVisibleWindow] = useState<ChartWindow | null>(null);
  const { data, availableVariables, overlay, loading, refreshing, error, reload } = useRunData(
    runId,
    dataRevision,
    selection,
    onDataRevisionObserved
  );
  const catalog = useMetricsCatalog();
  const phases = useRunPhases(runId);
  const plot = useRunPlotParams(runId);
  const [exportError, setExportError] = useState<string | null>(null);
  const [tableSlot, setTableSlot] = useState<number | null>(null);

  useEffect(() => {
    setSelection({});
    setVisibleWindow(null);
  }, [runId]);

  const metrics = useMemo(
    () =>
      plottableMetrics(
        availableVariables.length > 0 ? availableVariables : (data?.variables ?? []),
        catalog.data
      ),
    [availableVariables, data, catalog.data]
  );
  const availableCodes = useMemo(() => metrics.map((metric) => metric.code), [metrics]);

  // Precedence: an explicit list beats "show all", which beats the preset. Each of the
  // three is a thing the reader last said, in the order they could have said it.
  const requestedCodes = useMemo(() => {
    if (plot.metrics !== null) {
      return plot.metrics.filter((code) => availableCodes.includes(code));
    }
    if (plot.showAll) return availableCodes;
    return defaultSelection(plot.preset, availableCodes);
  }, [plot.metrics, plot.showAll, plot.preset, availableCodes]);

  // The cap is applied in exactly one place, to whatever was asked for. `?metrics=` used
  // to walk straight past it -- seventeen codes in the URL drew seventeen panels, which is
  // the wall of charts the cap exists to prevent, and no reader chose it: a shared link
  // and a browser back button both produce that URL.
  const selectedCodes = useMemo(
    () => requestedCodes.slice(0, MAX_PLOTTED_METRICS),
    [requestedCodes]
  );

  // Once the initial all-metric read has discovered this run's metric universe, every
  // subsequent representation names only what the reader selected.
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

  // A wheel gesture can emit dozens of linked-panel events. The last one wins after a
  // short quiet period, and changing the TanStack key aborts an obsolete in-flight read.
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
  /** How many metrics the cap dropped. Never silently: the grid footnote says so. */
  const cappedOut = requestedCodes.length - selectedCodes.length;

  const selectedMetrics = useMemo(
    () =>
      selectedCodes.flatMap((code) => {
        const metric = metrics.find((entry) => entry.code === code);
        return metric ? [metric] : [];
      }),
    [selectedCodes, metrics]
  );

  const assayPoints = useMemo(
    () => assayPointsByMetric(overlay.results, overlay.samples),
    [overlay.results, overlay.samples]
  );

  const runStartMs = useMemo(() => {
    if (!runStartTsUtc) return null;
    const parsed = Date.parse(runStartTsUtc);
    return Number.isFinite(parsed) ? parsed : null;
  }, [runStartTsUtc]);

  const slotColor = useCallback(
    (slot: number) => theme.series[slot % theme.series.length],
    [theme]
  );

  const markers = useMemo(
    () => (data ? runEventMarkers(data, events, runStartTsUtc) : []),
    [data, events, runStartTsUtc]
  );

  const band = useMemo(() => productionBand(phases, runStartMs), [phases, runStartMs]);

  // Memoised because it reaches the panels: a fresh tuple on every render would rebuild
  // every ECharts option under the cursor.
  const domain = useMemo(
    () => visibleWindow ?? (data ? sharedXDomain(data) : null),
    [data, visibleWindow]
  );

  const panels: MetricPanelSpec[] = useMemo(() => {
    if (!data) return [];
    return selectedMetrics.map((metric) => {
      const variable = data.variables.find((entry) => entry.variable_name === metric.code);
      const points = variable ? variablePoints(variable) : [];
      const assays = assayPoints.get(metric.code) ?? [];
      return {
        code: metric.code,
        name: metric.name,
        unit: metric.unit,
        points,
        assayPoints: assays,
        footnote: panelFootnote(variable, assays.length),
      };
    });
  }, [data, selectedMetrics, assayPoints]);

  const exportPanel = useCallback(
    async (slot: number) => {
      const panel = panels[slot];
      if (!panel || !domain) return;
      try {
        setExportError(null);
        // Imported on demand: the export module pulls in ECharts, and a static value
        // import would put it back in the page chunk.
        const { exportMetricPanelChart } = await import('@/components/charts/export-run-chart');
        exportMetricPanelChart({
          runName: data?.run_name ?? runId,
          chart: {
            metricName: panel.name,
            unit: panel.unit,
            points: panel.points,
            assayPoints: panel.assayPoints,
            events: markers,
            productionBand: band,
            xDomain: domain,
            xMode: plot.xMode,
            runStartMs,
            slot,
          },
        });
      } catch (err) {
        logError(err, { runId, metric: panel.code, operation: 'exportPanel' });
        // The chunk is fetched from a hashed URL a deploy has already replaced, so "try
        // again" is advice that cannot work.
        setExportError(
          isChunkLoadError(err)
            ? 'The export tools could not be loaded. Reload the page and try again.'
            : 'The panel could not be exported. Try again; if it keeps failing, reload the page.'
        );
      }
    },
    [panels, data, domain, runId, markers, band, plot.xMode, runStartMs]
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

  if (!domain) {
    return <RunDataEmptyState runId={runId} hasVariables={data.variables.length > 0} />;
  }

  const overlayVariables = selectedCodes.flatMap((code) => {
    const variable = data.variables.find((entry) => entry.variable_name === code);
    return variable ? [variable] : [];
  });
  const flaggedAssays = panels.some((panel) =>
    panel.assayPoints.some((point) => point.quality !== 'good')
  );
  /** Whether the sentences that describe the *grid* have a grid to describe. */
  const gridNotes = plot.layoutMode === 'panels' && panels.length > 0;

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
          xMode={plot.xMode}
          onXModeChange={plot.setXMode}
          clockAvailable={runStartMs !== null}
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

        {exportError && <output className="block text-sm text-destructive">{exportError}</output>}

        {panels.length === 0 ? (
          // The page's own empty-state vocabulary rather than a grey sentence: this is the
          // same kind of event as "no measurements yet" two states over, and it read as a
          // different one. No action -- the way out is the Add metric picker in the chip
          // bar directly above, and a second button would be a second answer to that.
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
            runStartTsUtc={runStartTsUtc}
            slotColor={slotColor}
            onZoomChange={setVisibleWindow}
          />
        ) : (
          <MetricPanelGrid
            panels={panels}
            groupId={`run-panels-${runId}`}
            xDomain={domain}
            xMode={plot.xMode}
            runStartMs={runStartMs}
            events={markers}
            productionBand={band}
            slotColor={slotColor}
            onExportPanel={(slot) => void exportPanel(slot)}
            onViewAsTable={setTableSlot}
            onZoomChange={setVisibleWindow}
          />
        )}

        {(gridNotes || cappedOut > 0) && (
          <p className="flex flex-wrap gap-x-2 text-xs text-muted-foreground">
            {gridNotes && (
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
                {flaggedAssays && <span>Hollow markers are assay points flagged suspect.</span>}
              </>
            )}
            {/* The cap is stated wherever it bites, Panels or Overlay -- a control that
                says "show all" and a grid that shows twelve cannot both be right. */}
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
          runStartMs={runStartMs}
          onOpenChange={(open) => !open && setTableSlot(null)}
        />
      </div>
    </FeatureErrorBoundary>
  );
}
