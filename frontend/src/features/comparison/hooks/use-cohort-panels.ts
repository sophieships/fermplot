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
import type {
  RunComparisonResponse,
  RunComparisonSeries,
  RunSummary,
} from '@/lib/validation/runs.schema';
import {
  alignmentAxisMode,
  alignmentRequestFields,
  type CompareAlignment,
  returnedSeriesFrame,
} from '../lib/compare-alignment';
import { type CohortPanel, cohortPanels, cohortXDomain } from '../lib/compare-cohort';
import { bandsInDomain, cohortEventBands, runsMissingAnchor } from '../lib/compare-events';
import { type ComparisonEmptyState, comparisonEmptyState } from '../lib/comparison-empty-state';
import {
  type ComparisonExclusionGroup,
  type ComparisonExclusionReason,
  comparisonExclusions,
} from '../lib/comparison-exclusions';
import { type ComparisonWarningGroup, groupComparisonWarnings } from '../lib/comparison-warnings';
import { useCohortMetrics } from './use-cohort-metrics';
import type { ComparisonSnapshot } from '../lib/comparison-provenance';
import { useComparisonData } from './use-comparison-data';
import type { UnitReconciliation } from './use-comparison-params';

export interface CohortPanelsInput {
  snapshot?: ComparisonSnapshot;
  runIds: readonly string[];
  selectedMetrics: readonly string[] | null;
  preset: MetricPresetId;
  showAll: boolean;
  alignment: CompareAlignment;
  units: UnitReconciliation;
  showInvalidated?: boolean;
  runSlots: ReadonlyMap<string, number>;
  runCache: ReadonlyMap<string, RunSummary>;
  onAlignmentFallback: (alignment: CompareAlignment) => void;
}

export interface CohortPanelsResult {
  metrics: PlottableMetric[];
  availableCodes: string[];
  plottedCodes: string[];
  plottedMetrics: PlottableMetric[];
  cappedOut: number;
  comparison: RunComparisonResponse | null;
  loading: boolean;
  stale: boolean;
  error: string | null;
  fallbackNotice: string | null;
  reload: () => void;
  runsById: ReadonlyMap<string, RunSummary>;
  runNames: ReadonlyMap<string, string>;
  failedRunIds: ReadonlySet<string>;
  cohort: CohortRun[];
  panels: CohortPanel[];
  xDomain: [number, number] | null;
  eventBands: MetricPanelEventBand[];
  exclusions: ComparisonExclusionGroup[];
  diagnostics: ComparisonWarningGroup[];
  emptyResult: ComparisonEmptyState | null;
  seriesFrame: Pick<RunComparisonSeries, 'frame' | 'anchor_event_type'> | null;
  axisMode: 'relative' | 'clock';
  metricsLoading: boolean;
  metricsError: Error | null;
  reloadMetrics: () => void;
}

export function useCohortPanels(input: CohortPanelsInput): CohortPanelsResult {
  const { runIds, selectedMetrics, preset, showAll, alignment, units, runSlots, runCache } = input;
  const { event_anchor: eventAnchor } = alignmentRequestFields(alignment);
  const axisMode = alignmentAxisMode(alignment);
  const metricCatalog = useCohortMetrics(runIds);

  const metrics = metricCatalog.metrics;
  const availableCodes = useMemo(() => metrics.map((metric) => metric.code), [metrics]);

  // Precedence: an explicit list, then "show all", then the preset.
  const requestedCodes = useMemo(() => {
    if (selectedMetrics !== null) {
      return selectedMetrics.filter((code) => availableCodes.includes(code));
    }
    if (showAll) return availableCodes;
    return defaultSelection(preset, availableCodes);
  }, [selectedMetrics, showAll, preset, availableCodes]);

  // The cap is applied here only: a shared link or the back button can carry a URL past it.
  const plottedCodes = useMemo(
    () => [...requestedCodes.slice(0, MAX_PLOTTED_METRICS)],
    [requestedCodes]
  );
  const cappedOut = requestedCodes.length - plottedCodes.length;

  // Only plotted metrics are requested; an unfiltered request asks for every metric of every run.
  const { comparison, loading, stale, error, fallbackNotice, reload } = useComparisonData(
    { runIds, metrics: plottedCodes, alignment, snapshot: input.snapshot, showInvalidated: input.showInvalidated, enabled: plottedCodes.length > 0 },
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

  const exclusions = useMemo(
    () => (comparison ? comparisonExclusions(comparison) : []),
    [comparison]
  );

  // An excluded run did load; the axis note says why it is off the axis, so the
  // "did not load" banner must not claim it failed.
  const failedRunIds = useMemo(() => {
    if (!comparison) return new Set<string>();
    const withSeries = new Set(comparison.series.map((series) => series.run_id));
    const excluded = new Set(exclusions.flatMap((group) => group.runIds));
    return new Set(runIds.filter((runId) => !withSeries.has(runId) && !excluded.has(runId)));
  }, [comparison, runIds, exclusions]);

  // Memoised: this hook runs on every cursor move and the strip re-renders on a new array.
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

  const offlineCodes = useMemo(() => new Set((comparison?.metrics ?? [])
    .filter((metric) => metric.measurement_category === 'offline_assay')
    .map((metric) => metric.variable_name)), [comparison]);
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

  // Memoised: a fresh tuple would rebuild every ECharts option on every cursor move.
  const xDomain = useMemo(() => cohortXDomain(panels), [panels]);

  const cohortRunEvents = useMemo(() => new Map(Object.entries(comparison?.events ?? {})), [comparison]);

  /** Runs the server reported no anchor for. */
  const missingAnchorRunIds = useMemo(
    () => (comparison ? runsMissingAnchor(comparison.warnings) : new Set<string>()),
    [comparison]
  );

  const eventBands = useMemo(() => {
    if (!comparison) return [];
    const runs = runIds.map((runId) => {
      // An unanchored run is off the anchored axis, so its bands would sit in the frame
      // its own origin defines, next to curves measured from the anchor.
      if (eventAnchor && missingAnchorRunIds.has(runId)) {
        return { runId, events: [], originMs: null };
      }
      const events = cohortRunEvents.get(runId) ?? [];
      const anchor = eventAnchor
        ? events.find((event) => event.event_type === eventAnchor)?.event_ts_utc
        : null;
      const originIso = anchor ?? runsById.get(runId)?.origin_ts_utc ?? null;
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

  /** Warnings not already stated by the footnotes (decimation) or their own sentences (exclusions, unit). */
  const diagnostics = useMemo(() => {
    if (!comparison) return [];
    // By group, not by code: a run can warn without being excluded -- an anchorless run
    // whose metric has no numeric rows, or `missing_absolute_timestamps` on an absolute
    // read that keeps its points -- and nothing else on the page would report those.
    const spokenFor = new Set(exclusions.map((group) => group.reason));
    return groupComparisonWarnings(comparison, runNames).filter(
      (group) =>
        group.code !== 'series_downsampled' &&
        group.code !== 'unit_mismatch' &&
        !spokenFor.has(group.code as ComparisonExclusionReason)
    );
  }, [comparison, runNames, exclusions]);

  const emptyResult = useMemo(
    () => (comparison ? comparisonEmptyState(comparison, runNames) : null),
    [comparison, runNames]
  );

  const seriesFrame = useMemo(
    () => (comparison ? returnedSeriesFrame(comparison.series) : null),
    [comparison]
  );

  return {
    metrics,
    availableCodes,
    plottedCodes,
    plottedMetrics,
    cappedOut,
    comparison,
    loading,
    stale,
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
    seriesFrame,
    axisMode,
    metricsLoading: metricCatalog.loading,
    metricsError: metricCatalog.error,
    reloadMetrics: metricCatalog.reload,
  };
}
