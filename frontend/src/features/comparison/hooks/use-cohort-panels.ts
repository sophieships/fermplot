import { useMemo } from 'react';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import type { CohortRun } from '@/features/comparison/components/cohort-strip';
import {
  defaultSelection,
  MAX_PLOTTED_METRICS,
  type MetricPresetId,
} from '@/features/runs/lib/metric-presets';
import type { PlottableMetric } from '@/features/runs/lib/plottable-metrics';
import type { RunComparisonResponse, RunSummary } from '@/lib/api/endpoints/runs';
import { assignRunStyles } from '@/lib/run-styles';
import { type SeriesDescriptor, seriesClockOriginMs } from '@/lib/series-identity';
import { alignmentAxisMode, type CompareAlignment } from '../lib/compare-alignment';
import { type CohortPanel, cohortPanels, cohortXDomain } from '../lib/compare-cohort';
import { bandsInDomain, bandsNarrowerThanHalf, cohortEventBands } from '../lib/compare-events';
import type { CompareColumn } from '../lib/compare-summary';
import { type ComparisonEmptyState, comparisonEmptyState } from '../lib/comparison-empty-state';
import {
  type ComparisonExclusionGroup,
  type ComparisonExclusionReason,
  comparisonExclusions,
} from '../lib/comparison-exclusions';
import type { ComparisonSnapshot } from '../lib/comparison-provenance';
import { type ComparisonWarningGroup, groupComparisonWarnings } from '../lib/comparison-warnings';
import { useCohortMetrics } from './use-cohort-metrics';
import { useComparisonData } from './use-comparison-data';
import type { UnitReconciliation } from './use-comparison-params';
import { useRunConditions } from './use-run-conditions';

export interface CohortPanelsInput {
  snapshot?: ComparisonSnapshot;
  columns?: readonly CompareColumn[];
  runIds: readonly string[];
  selectedMetrics: readonly string[] | null;
  preset: MetricPresetId;
  showAll: boolean;
  alignment: CompareAlignment;
  occurrence?: RunComparisonResponse['request']['occurrence'];
  units: UnitReconciliation;
  showInvalidated?: boolean;
  runSlots: ReadonlyMap<string, number>;
  runCache: ReadonlyMap<string, RunSummary>;
  onAlignmentFallback: (alignment: CompareAlignment) => void;
}

export interface CohortPanelsResult {
  metrics: PlottableMetric[];
  assayMetrics: PlottableMetric[];
  availableCodes: string[];
  plottedCodes: string[];
  plottedMetrics: PlottableMetric[];
  cappedOut: number;
  comparison: RunComparisonResponse | null;
  loading: boolean;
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
  events: RunComparisonResponse['events'];
  exclusions: ComparisonExclusionGroup[];
  diagnostics: ComparisonWarningGroup[];
  emptyResult: ComparisonEmptyState | null;
  axisMode: 'relative' | 'clock';
  metricsLoading: boolean;
  metricsError: Error | null;
  reloadMetrics: () => void;
}

export function useCohortPanels(input: CohortPanelsInput): CohortPanelsResult {
  const { runIds, selectedMetrics, preset, showAll, alignment, units, runSlots, runCache } = input;
  const axisMode = alignmentAxisMode(alignment);
  const metricCatalog = useCohortMetrics(runIds);

  const metrics = metricCatalog.metrics;
  const assayMetrics = metricCatalog.assayMetrics;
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

  const atTimes = (input.columns ?? []).flatMap((column) =>
    column.aggregation === 'at_t' &&
    (plottedCodes.includes(column.metricCode) ||
      assayMetrics.some((metric) => metric.code === column.metricCode))
      ? [{ metric_code: column.metricCode, requested_hours: column.atHours ?? 0 }]
      : []
  );

  // Only plotted metrics are requested; an unfiltered request asks for every metric of every run.
  const { comparison, loading, error, fallbackNotice, reload } = useComparisonData(
    {
      runIds,
      metrics: plottedCodes,
      assayMetricCodes:
        plottedCodes.length === 0 ? assayMetrics.map((metric) => metric.code) : undefined,
      atTimes,
      alignment,
      occurrence: input.occurrence ?? undefined,
      snapshot: input.snapshot,
      showInvalidated: input.showInvalidated,
      enabled: plottedCodes.length > 0 || atTimes.length > 0,
    },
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
    if (!comparison || plottedCodes.length === 0) return new Set<string>();
    const withSeries = new Set(comparison.series.map((series) => series.run_id));
    const excluded = new Set(exclusions.flatMap((group) => group.runIds));
    return new Set(runIds.filter((runId) => !withSeries.has(runId) && !excluded.has(runId)));
  }, [comparison, runIds, exclusions, plottedCodes.length]);

  const conditions = useRunConditions(runIds, runsById);
  const runStyles = useMemo(
    () => assignRunStyles(runIds, runSlots, conditions),
    [runIds, runSlots, conditions]
  );

  const eventAlignment = comparison?.event_alignment;
  // Memoised: this hook runs on every cursor move and the strip re-renders on a new array.
  const cohort: CohortRun[] = useMemo(
    () =>
      runIds.map((runId) => ({
        id: runId,
        name: runNames.get(runId) ?? runId,
        ...(runStyles.get(runId) ?? { slot: 0, dash: 0, condition: null }),
        failed: failedRunIds.has(runId),
        noAnchor: eventAlignment?.anchors.some(
          (anchor) => anchor.run_id === runId && anchor.status !== 'found'
        ),
      })),
    [runIds, runNames, runStyles, failedRunIds, eventAlignment]
  );

  const plottedMetrics = useMemo(
    () =>
      plottedCodes.flatMap((code) => {
        const metric = metrics.find((entry) => entry.code === code);
        return metric ? [metric] : [];
      }),
    [plottedCodes, metrics]
  );

  const offlineCodes = useMemo(
    () =>
      new Set(
        (comparison?.metrics ?? [])
          .filter((metric) => metric.measurement_category === 'offline_assay')
          .map((metric) => metric.variable_name)
      ),
    [comparison]
  );
  const panels = useMemo(
    () =>
      comparison
        ? cohortPanels({
            comparison,
            metricCodes: plottedCodes,
            runIds,
            runStyles,
            runNames,
            units,
            mode: axisMode,
            offlineCodes,
          })
        : [],
    [comparison, plottedCodes, runIds, runStyles, runNames, units, axisMode, offlineCodes]
  );

  // Memoised: a fresh tuple would rebuild every ECharts option on every cursor move.
  const xDomain = useMemo(() => cohortXDomain(panels), [panels]);

  const cohortRunEvents = useMemo(
    () => new Map(Object.entries(comparison?.events ?? {})),
    [comparison]
  );

  const eventBands = useMemo(() => {
    if (!comparison) return [];
    const descriptorByRun = new Map<string, SeriesDescriptor>();
    for (const series of comparison.series) {
      if (!descriptorByRun.has(series.run_id)) {
        descriptorByRun.set(series.run_id, series.descriptor);
      }
    }
    const runs = runIds.map((runId) => {
      const descriptor = descriptorByRun.get(runId);
      return {
        runId,
        events: cohortRunEvents.get(runId) ?? [],
        originMs: descriptor ? seriesClockOriginMs(descriptor) : null,
        anchorEventId: descriptor?.view.anchor_event_id,
      };
    });
    const bands = bandsInDomain(cohortEventBands(runs, axisMode), xDomain);
    return axisMode === 'clock' ? bandsNarrowerThanHalf(bands, xDomain) : bands;
  }, [comparison, cohortRunEvents, runIds, axisMode, xDomain]);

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

  return {
    metrics,
    assayMetrics,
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
    events: comparison?.events ?? metricCatalog.events,
    exclusions,
    diagnostics,
    emptyResult,
    axisMode,
    metricsLoading: metricCatalog.loading,
    metricsError: metricCatalog.error,
    reloadMetrics: metricCatalog.reload,
  };
}
