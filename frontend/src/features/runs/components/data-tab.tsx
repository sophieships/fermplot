'use client';

import dynamic from 'next/dynamic';
import { useCallback, useEffect, useRef, useState } from 'react';
import type { RunChartExportFormat } from '@/components/charts/export-run-chart';
import { RUN_CHART_HEIGHT_CLASS } from '@/components/charts/run-chart-height';
import { hasRunTimeSeriesPoints } from '@/components/charts/run-time-series-options';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Skeleton } from '@/components/ui/skeleton';
import { PlotBuilder } from '@/features/runs/components/plot-builder';
import { RunDataEmptyState } from '@/features/runs/components/run-data-empty-state';
import { usePlotLayout } from '@/features/runs/hooks/use-plot-layout';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { assayResultsAPI, type BoundedListResult, samplesAPI } from '@/lib/api/endpoints/samples';
import { isChunkLoadError, logError } from '@/lib/error-utils';
import type {
  RunDataResponse,
  RunDataVariable,
  RunEventSummary,
} from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';

// ECharts was 219 kB of the /runs/[id] first load until this went dynamic. The
// skeleton below stands in for the chart for as long as that chunk takes, so it
// is sized from the chart's own height class rather than a copy of it -- a
// skeleton of a different height makes the tab jump when the chunk lands.
const CHART_SKELETON_CLASS = `${RUN_CHART_HEIGHT_CLASS} w-full`;

const RunTimeSeriesChart = dynamic(
  () => import('@/components/charts/run-time-series-chart').then((m) => m.RunTimeSeriesChart),
  { ssr: false, loading: () => <Skeleton className={CHART_SKELETON_CLASS} /> }
);

/** Stable identity, so the layout hook does not re-fold on every render before the data lands. */
const NO_VARIABLES: RunDataVariable[] = [];

/**
 * The largest returned and stored point counts across the variables the server
 * decimated, or null when it decimated nothing.
 *
 * Per variable rather than summed: `max_points` is a per-variable cap (see the
 * 2026-08-25 amendment in `docs/contracts/run-data.md`), so "N of M points per
 * variable" is the sentence the numbers actually support.
 */
function downsampleCounts(data: RunDataResponse): { returned: number; original: number } | null {
  let returned = 0;
  let original = 0;
  for (const variable of data.variables) {
    if (!variable.downsampled) continue;
    returned = Math.max(returned, variable.times.length);
    original = Math.max(original, variable.original_point_count ?? variable.times.length);
  }
  return original > returned ? { returned, original } : null;
}

interface DataTabProps {
  runId: string;
  refreshKey: number;
  /** The run's events; the chart draws them as markers on the time axis. */
  events?: readonly RunEventSummary[];
  /** The run's wall-clock start, which is what places an event on elapsed time. */
  runStartTsUtc?: string | null;
}

export function DataTab({ runId, refreshKey, events, runStartTsUtc }: DataTabProps) {
  const [data, setData] = useState<RunDataResponse | null>(null);
  const [assayResults, setAssayResults] = useState<AssayResultRead[]>([]);
  const [samples, setSamples] = useState<SampleRead[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [assayResultTotal, setAssayResultTotal] = useState(0);
  const [sampleTotal, setSampleTotal] = useState(0);
  const [assayResultsTruncated, setAssayResultsTruncated] = useState(false);
  const [samplesTruncated, setSamplesTruncated] = useState(false);
  const [assayResultsUnavailable, setAssayResultsUnavailable] = useState(false);
  const [samplesUnavailable, setSamplesUnavailable] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const loadGeneration = useRef(0);
  // `runId`, not `data`: a refresh keeps the layout.
  const { layout, setAxis, toggleVariable, resetToAuto, isCustom } = usePlotLayout(
    runId,
    data?.variables ?? NO_VARIABLES
  );

  const load = useCallback(
    async (refreshRequestKey: number) => {
      const generation = ++loadGeneration.current;
      try {
        setLoading(true);
        setError(null);
        // A failure from the run this reload replaces would otherwise sit over
        // the new one's healthy chart.
        setExportError(null);
        const [response, overlayResults, overlaySamples] = await Promise.all([
          runsAPI.getData(runId),
          assayResultsAPI
            .listAllRun(runId)
            .then((result) => ({ result, unavailable: false }))
            .catch((overlayError) => {
              logError(overlayError, {
                runId,
                refreshKey: refreshRequestKey,
                operation: 'fetchAssayOverlay',
              });
              return {
                result: {
                  items: [],
                  total: 0,
                  truncated: false,
                } satisfies BoundedListResult<AssayResultRead>,
                unavailable: true,
              };
            }),
          samplesAPI
            .listAllRun(runId)
            .then((result) => ({ result, unavailable: false }))
            .catch((overlayError) => {
              logError(overlayError, {
                runId,
                refreshKey: refreshRequestKey,
                operation: 'fetchSampleOverlay',
              });
              return {
                result: {
                  items: [],
                  total: 0,
                  truncated: false,
                } satisfies BoundedListResult<SampleRead>,
                unavailable: true,
              };
            }),
        ]);
        if (generation !== loadGeneration.current) return;

        setData(response);
        setAssayResults(overlayResults.result.items);
        setSamples(overlaySamples.result.items);
        setAssayResultTotal(overlayResults.result.total);
        setSampleTotal(overlaySamples.result.total);
        setAssayResultsTruncated(overlayResults.result.truncated);
        setSamplesTruncated(overlaySamples.result.truncated);
        setAssayResultsUnavailable(overlayResults.unavailable);
        setSamplesUnavailable(overlaySamples.unavailable);
      } catch (err) {
        if (generation !== loadGeneration.current) return;
        logError(err, { runId, refreshKey: refreshRequestKey, operation: 'fetchData' });
        setError(err instanceof Error ? err.message : 'Failed to load run data');
      } finally {
        if (generation === loadGeneration.current) setLoading(false);
      }
    },
    [runId]
  );

  // Imported on demand, not with the page: the export module pulls in ECharts,
  // for the same first-load reason the chart above is dynamic. The static import
  // of its format type has to stay `import type` -- a value import from that
  // module would put ECharts back in the page chunk.
  const exportChart = useCallback(
    async (runData: RunDataResponse, format: RunChartExportFormat) => {
      try {
        setExportError(null);
        const { exportRunChart } = await import('@/components/charts/export-run-chart');
        exportRunChart({
          data: runData,
          // The layout the user is looking at, not a fresh auto assignment:
          // #465 made it owned state, and an export that ignored it would
          // publish a different figure from the one on screen.
          layout,
          format,
          runName: runData.run_name,
          // Shaped as the chart shapes it: an export missing the assay points
          // the user is looking at is a different figure, not a smaller one.
          overlay: assayResults.length > 0 ? { results: assayResults, samples } : undefined,
          // Same reason as the overlay: the markers are part of the figure on
          // screen, so a figure without them is a different one.
          events,
          runStartTsUtc,
        });
      } catch (err) {
        logError(err, { runId, format, operation: 'exportChart' });
        // The chunk is fetched from a hashed URL a deploy has already replaced,
        // so "try again" is advice that cannot work: a second click asks for the
        // same missing file, and only a reload picks up the new build.
        setExportError(
          isChunkLoadError(err)
            ? 'The export tools could not be loaded. Reload the page and try again.'
            : 'The chart could not be exported. Try again; if it keeps failing, reload the page.'
        );
      }
    },
    [runId, assayResults, samples, layout, events, runStartTsUtc]
  );

  useEffect(() => {
    void load(refreshKey);
    return () => {
      loadGeneration.current += 1;
    };
  }, [load, refreshKey]);

  if (loading) return <Skeleton className={CHART_SKELETON_CLASS} />;
  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-8 text-center">
        <p className="text-destructive mb-4">{error}</p>
        <Button variant="outline" onClick={() => void load(refreshKey)}>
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
  if (!hasRunTimeSeriesPoints(data)) {
    return <RunDataEmptyState runId={runId} hasVariables={data.variables.length > 0} />;
  }

  const downsampling = downsampleCounts(data);

  return (
    <FeatureErrorBoundary featureName="Chart">
      <div className="min-w-0 space-y-3 overflow-hidden">
        {(assayResultsTruncated ||
          samplesTruncated ||
          assayResultsUnavailable ||
          samplesUnavailable) && (
          <Alert variant="warning" className="px-3 py-2">
            <AlertDescription className="block">
              The assay overlay is incomplete.
              {assayResultsUnavailable && ' Assay results could not be loaded.'}
              {samplesUnavailable && ' Samples could not be loaded.'}
              {assayResultsTruncated &&
                ` Loaded ${assayResults.length} of ${assayResultTotal} results.`}
              {samplesTruncated && ` Loaded ${samples.length} of ${sampleTotal} samples.`} The
              remaining records are not plotted.
            </AlertDescription>
          </Alert>
        )}
        {downsampling && (
          // Information, not a fault: the server decimated for the wire and kept
          // the extrema, so nothing the reader can see is missing a peak. That is
          // why it is `info` and why the sentence says what was preserved.
          <Alert variant="info" className="px-3 py-2" data-testid="downsampling-notice">
            <AlertDescription className="block">
              {`Showing ${downsampling.returned.toLocaleString()} of ${downsampling.original.toLocaleString()} points per variable — extrema preserved`}
            </AlertDescription>
          </Alert>
        )}
        <PlotBuilder
          variables={data.variables}
          layout={layout}
          onToggleVariable={toggleVariable}
          onSetAxis={setAxis}
          onReset={resetToAuto}
          isCustom={isCustom}
        />
        <div className="flex items-center justify-end gap-3">
          {exportError && <output className="text-sm text-destructive">{exportError}</output>}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="outline" size="sm">
                Export
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => void exportChart(data, 'svg')}>
                SVG (1200×400)
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => void exportChart(data, 'png')}>
                PNG (2400×800 @2x)
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        <RunTimeSeriesChart
          data={data}
          layout={layout}
          assayResults={assayResults}
          samples={samples}
          events={events}
          runStartTsUtc={runStartTsUtc}
        />
      </div>
    </FeatureErrorBoundary>
  );
}
