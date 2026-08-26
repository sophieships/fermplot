'use client';

import { useMemo } from 'react';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import type { CohortRun } from '@/features/comparison/components/cohort-strip';
import {
  defaultSelection,
  MAX_PLOTTED_METRICS,
  type MetricPresetId,
} from '@/features/runs/lib/metric-presets';
import type { PlottableMetric } from '@/features/runs/lib/plottable-metrics';
import type { RunComparisonResponse, RunSummary } from '@/lib/validation/runs.schema';
import {
  alignmentAxisMode,
  alignmentRequestFields,
  type CompareAlignment,
} from '../lib/compare-alignment';
import { type CohortPanel, cohortPanels, cohortXDomain } from '../lib/compare-cohort';
import { bandsInDomain, cohortEventBands, runsMissingAnchor } from '../lib/compare-events';
import { type ComparisonEmptyState, comparisonEmptyState } from '../lib/comparison-empty-state';
import { type ComparisonWarningGroup, groupComparisonWarnings } from '../lib/comparison-warnings';
import { useCohortEvents } from './use-cohort-events';
import { useCohortMetrics } from './use-cohort-metrics';
import { useComparisonData } from './use-comparison-data';
import type { UnitReconciliation } from './use-comparison-params';

/**
 * Everything the cohort resolves to, in one place.
 *
 * The view's job is layout; this is the chain that gets there — which metrics are plotted,
 * what the server was asked for, what came back, which runs it could not answer for, and
 * what the panels and the bands are once unit reconciliation has had its say. Kept out of
 * the component because the order of that chain matters (the request depends on the
 * plotted codes, the panels on the request, the bands on the panels' domain) and it reads
 * as an argument rather than as a component's preamble.
 */

export interface CohortPanelsInput {
  runIds: readonly string[];
  /** Hand-picked metric codes, or null when the grid is following the preset. */
  selectedMetrics: readonly string[] | null;
  preset: MetricPresetId;
  showAll: boolean;
  alignment: CompareAlignment;
  units: UnitReconciliation;
  runSlots: ReadonlyMap<string, number>;
  /** Names for runs the comparison has not answered for yet — a chip needs one at once. */
  runCache: ReadonlyMap<string, RunSummary>;
  /**
   * Called when clock time turned out to be unplottable and elapsed hours was used.
   *
   * The alignment lives in the URL, which only the view owns, so the retry reports rather
   * than writes — see `use-comparison-data.ts`.
   */
  onAlignmentFallback: (alignment: CompareAlignment) => void;
}

export interface CohortPanelsResult {
  metrics: PlottableMetric[];
  availableCodes: string[];
  plottedCodes: string[];
  plottedMetrics: PlottableMetric[];
  /** How many metrics the cap dropped. Never silently: the grid footnote says so. */
  cappedOut: number;
  comparison: RunComparisonResponse | null;
  loading: boolean;
  error: string | null;
  fallbackNotice: string | null;
  reload: () => void;
  runsById: ReadonlyMap<string, RunSummary>;
  runNames: ReadonlyMap<string, string>;
  /** Runs the response carried no series at all for: the banner names them. */
  failedRunIds: ReadonlySet<string>;
  cohort: CohortRun[];
  panels: CohortPanel[];
  xDomain: [number, number] | null;
  eventBands: MetricPanelEventBand[];
  /** Runs the server could not find the alignment's anchor event on. */
  missingAnchorRunIds: ReadonlySet<string>;
  /** What the server flagged, minus the facts the footnotes already state. */
  diagnostics: ComparisonWarningGroup[];
  emptyResult: ComparisonEmptyState | null;
  axisMode: 'relative' | 'clock';
  /** Whether the metric list is still resolving, which is not the same as "no metrics". */
  metricsLoading: boolean;
}

export function useCohortPanels(input: CohortPanelsInput): CohortPanelsResult {
  const { runIds, selectedMetrics, preset, showAll, alignment, units, runSlots, runCache } = input;
  const { event_anchor: eventAnchor } = alignmentRequestFields(alignment);
  const axisMode = alignmentAxisMode(alignment);
  const metricCatalog = useCohortMetrics(runIds);

  const metrics = metricCatalog.metrics;
  const availableCodes = useMemo(() => metrics.map((metric) => metric.code), [metrics]);

  // Precedence: an explicit list beats "show all", which beats the preset — each of the
  // three is a thing the reader last said, in the order they could have said it.
  const requestedCodes = useMemo(() => {
    if (selectedMetrics !== null) {
      return selectedMetrics.filter((code) => availableCodes.includes(code));
    }
    if (showAll) return availableCodes;
    return defaultSelection(preset, availableCodes);
  }, [selectedMetrics, showAll, preset, availableCodes]);

  // The cap is applied in exactly one place, to whatever was asked for: a shared link and
  // a back button both produce a URL that would otherwise walk straight past it.
  const plottedCodes = useMemo(
    () => [...requestedCodes.slice(0, MAX_PLOTTED_METRICS)],
    [requestedCodes]
  );
  const cappedOut = requestedCodes.length - plottedCodes.length;

  // Only the plotted metrics are requested: an unfiltered request would ask the server for
  // every metric of every run, and a cohort of six corpus runs is seventeen of them.
  const { comparison, loading, error, fallbackNotice, reload } = useComparisonData(
    // Nothing to ask for until a metric is plotted — and nothing to draw either, so the
    // grid's own empty state is the answer rather than a request for everything.
    { runIds, metrics: plottedCodes, alignment, enabled: plottedCodes.length > 0 },
    input.onAlignmentFallback
  );

  const runsById = useMemo(() => {
    const map = new Map(runCache);
    for (const run of comparison?.runs ?? []) map.set(String(run.id), run);
    return map;
  }, [runCache, comparison]);

  const runNames = useMemo(() => {
    const names = new Map<string, string>();
    for (const [runId, run] of runsById) names.set(runId, run.name);
    return names;
  }, [runsById]);

  const failedRunIds = useMemo(() => {
    if (!comparison) return new Set<string>();
    const withSeries = new Set(comparison.series.map((series) => series.run_id));
    return new Set(runIds.filter((runId) => !withSeries.has(runId)));
  }, [comparison, runIds]);

  // Memoised: the strip and the mobile sheet re-render on a new array, and this hook runs
  // on every cursor move the grid reports. Nothing here follows the cursor.
  const cohort: CohortRun[] = useMemo(
    () =>
      runIds.map((runId) => ({
        id: runId,
        name: runNames.get(runId) ?? runId,
        slot: runSlots.get(runId) ?? 0,
        failed: failedRunIds.has(runId),
      })),
    [runIds, runNames, runSlots, failedRunIds]
  );

  const plottedMetrics = useMemo(
    () =>
      plottedCodes.flatMap((code) => {
        const metric = metrics.find((entry) => entry.code === code);
        return metric ? [metric] : [];
      }),
    [plottedCodes, metrics]
  );

  const offlineCodes = metricCatalog.offlineCodes;
  const panels = useMemo(
    () =>
      comparison
        ? cohortPanels({
            comparison,
            metricCodes: plottedCodes,
            runIds,
            runSlots,
            runNames,
            units,
            mode: axisMode,
            offlineCodes,
          })
        : [],
    [comparison, plottedCodes, runIds, runSlots, runNames, units, axisMode, offlineCodes]
  );

  // Memoised because it reaches the panels: a fresh tuple on every render would rebuild
  // every ECharts option under the cursor.
  const xDomain = useMemo(() => cohortXDomain(panels), [panels]);

  const cohortRunEvents = useCohortEvents(runIds);

  /**
   * Runs the server could not find the anchor event on.
   *
   * Their points fall back to raw `time_hours`, so they are drawn from their own start
   * rather than from the act the alignment names — the same picture with a different
   * meaning, and nothing on screen would otherwise say so.
   */
  const missingAnchorRunIds = useMemo(
    () => (comparison ? runsMissingAnchor(comparison.warnings) : new Set<string>()),
    [comparison]
  );

  const eventBands = useMemo(() => {
    if (!comparison) return [];
    const runs = runIds.map((runId) => {
      const events = cohortRunEvents.get(runId) ?? [];
      const anchor =
        eventAnchor && !missingAnchorRunIds.has(runId)
          ? events.find((event) => event.event_type === eventAnchor)?.event_ts_utc
          : null;
      // The same fallback the response's own points took: a run the anchor could not be
      // found on keeps its raw `time_hours`, which is elapsed from its start.
      const originIso = anchor ?? runsById.get(runId)?.run_start_ts_utc ?? null;
      const originMs = originIso ? Date.parse(originIso) : null;
      return {
        runId,
        events,
        originMs: originMs !== null && Number.isFinite(originMs) ? originMs : null,
      };
    });
    return bandsInDomain(cohortEventBands(runs, axisMode), xDomain);
  }, [
    comparison,
    cohortRunEvents,
    runIds,
    runsById,
    eventAnchor,
    axisMode,
    xDomain,
    missingAnchorRunIds,
  ]);

  /**
   * Everything else the server flagged, as a quiet line rather than a stack of cards.
   *
   * Decimation is dropped: the panel footnotes state it, and it is a rendering fact rather
   * than a condition. The anchor and the unit warnings have their own sentences, so a card
   * for them would be the same fact twice.
   */
  const diagnostics = useMemo(() => {
    if (!comparison) return [];
    return groupComparisonWarnings(comparison, runNames).filter(
      (group) =>
        group.code !== 'series_downsampled' &&
        group.code !== 'missing_anchor' &&
        group.code !== 'unit_mismatch'
    );
  }, [comparison, runNames]);

  /** Why an empty response is empty, in the vocabulary of the control that caused it. */
  const emptyResult = useMemo(
    () => (comparison ? comparisonEmptyState(comparison, runNames) : null),
    [comparison, runNames]
  );

  return {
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
    metricsLoading: metricCatalog.loading,
  };
}
