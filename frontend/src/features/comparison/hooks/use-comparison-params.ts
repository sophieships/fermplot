import { getRouteApi } from '@tanstack/react-router';
import { useCallback, useMemo } from 'react';
import {
  type CompareAlignment,
  DEFAULT_COMPARE_ALIGNMENT,
  parseCompareAlignment,
  parseEventOccurrence,
} from '@/features/comparison/lib/compare-alignment';
import {
  type CompareColumn,
  parseCompareColumns,
  serializeCompareColumns,
} from '@/features/comparison/lib/compare-summary';
import { type QueryChanges, useQueryWriter } from '@/hooks/use-query-writer';
import {
  DEFAULT_METRIC_PRESET,
  METRICS_PARAM,
  type MetricPresetId,
  PRESET_PARAM,
  parseMetricPreset,
  SHOW_ALL_PARAM,
} from '@/lib/metric-presets';
import type { ComparisonGroup } from '@/lib/validation/runs.schema';
import type { EventOccurrence } from '@/lib/validation/series.schema';
import { type ComparisonSnapshot, parseComparisonSnapshot } from '../lib/comparison-provenance';
import { parseTreatmentSpread, type TreatmentSpread } from '../lib/treatment-statistics';

const compareRoute = getRouteApi('/_dashboard/analytics/compare');

export type ComparisonViewMode = 'grid' | 'overlay';

export type UnitReconciliation = 'strict' | 'warn';

export interface ComparisonParams {
  selectedRunIds: string[];
  group: ComparisonGroup;
  spread: TreatmentSpread;
  selectedMetrics: string[] | null;
  preset: MetricPresetId;
  showAll: boolean;
  showInvalidated: boolean;
  alignment: CompareAlignment;
  occurrence?: EventOccurrence;
  viewMode: ComparisonViewMode;
  units: UnitReconciliation;
  columns: CompareColumn[];
  snapshot?: ComparisonSnapshot;
}

const RUNS_PARAM = 'runs';
const GROUP_PARAM = 'group';
const INVALIDATED_PARAM = 'invalidated';
const ALIGN_PARAM = 'align';
const OCCURRENCE_PARAM = 'occurrence';
const VIEW_PARAM = 'view';
const UNITS_PARAM = 'units';
const COLUMNS_PARAM = 'cols';

const SNAPSHOT_BOUND_PARAMS = [
  RUNS_PARAM,
  GROUP_PARAM,
  METRICS_PARAM,
  PRESET_PARAM,
  SHOW_ALL_PARAM,
  ALIGN_PARAM,
  OCCURRENCE_PARAM,
  INVALIDATED_PARAM,
];

function parseIds(value: string | null): string[] {
  if (!value) return [];
  return [
    ...new Set(
      value
        .split(',')
        .map((entry) => entry.trim())
        .filter(Boolean)
    ),
  ];
}

function parseViewMode(value: string | undefined): ComparisonViewMode {
  return value === 'overlay' ? 'overlay' : 'grid';
}

function parseUnits(value: string | undefined): UnitReconciliation {
  return value === 'warn' ? 'warn' : 'strict';
}

export interface ComparisonParamsApi extends ComparisonParams {
  setRuns: (runIds: readonly string[]) => void;
  setGroup: (group: ComparisonGroup) => void;
  setSpread: (spread: TreatmentSpread) => void;
  removeRun: (runId: string) => void;
  setMetrics: (codes: readonly string[]) => void;
  setPreset: (preset: MetricPresetId) => void;
  setShowAll: (showAll: boolean) => void;
  setShowInvalidated: (showInvalidated: boolean) => void;
  setAlignment: (alignment: CompareAlignment, occurrence?: EventOccurrence) => void;
  setViewMode: (mode: ComparisonViewMode) => void;
  setUnits: (units: UnitReconciliation) => void;
  setColumns: (columns: readonly CompareColumn[]) => void;
  restore: (params: Partial<ComparisonParams>) => void;
}

export function useComparisonParams(): ComparisonParamsApi {
  const search = compareRoute.useSearch();
  // `replace`, not `push`: switching Grid and Overlay is not a history step.
  const writeQuery = useQueryWriter();

  const metricsParam = search[METRICS_PARAM] ?? null;
  const runsParam = search[RUNS_PARAM] ?? null;
  const columnsParam = search[COLUMNS_PARAM] ?? null;
  const snapshotParam = search.snapshot ?? null;
  const snapshot = useMemo(() => parseComparisonSnapshot(snapshotParam), [snapshotParam]);

  // Memoised on the raw strings: a fresh array here reaches the panels as a fresh `chart`
  // prop, and `echarts-for-react` answers that by disposing every instance on the page.
  const selectedRunIds = useMemo(() => parseIds(runsParam), [runsParam]);
  const selectedMetrics = useMemo(
    () => (metricsParam === null ? null : parseIds(metricsParam)),
    [metricsParam]
  );
  const columns = useMemo(() => parseCompareColumns(columnsParam), [columnsParam]);

  const write = useCallback(
    (changes: QueryChanges) =>
      writeQuery(
        SNAPSHOT_BOUND_PARAMS.some((key) => key in changes)
          ? { ...changes, snapshot: null }
          : changes
      ),
    [writeQuery]
  );

  const alignment = parseCompareAlignment(search[ALIGN_PARAM] ?? null);
  const params: ComparisonParams = {
    selectedRunIds,
    group: search[GROUP_PARAM] === 'treatment' && alignment !== 'clock' ? 'treatment' : 'run',
    spread: parseTreatmentSpread(search.band),
    selectedMetrics,
    snapshot,
    preset: parseMetricPreset(search[PRESET_PARAM] ?? null),
    showAll: search[SHOW_ALL_PARAM] === '1',
    showInvalidated: search[INVALIDATED_PARAM] === '1',
    alignment,
    occurrence: parseEventOccurrence(search[OCCURRENCE_PARAM]),
    viewMode: parseViewMode(search[VIEW_PARAM]),
    units: parseUnits(search[UNITS_PARAM]),
    columns,
  };

  const setRuns = useCallback(
    (runIds: readonly string[]) => write({ [RUNS_PARAM]: [...new Set(runIds)].join(',') || null }),
    [write]
  );

  return {
    ...params,
    setRuns,
    setGroup: (group) => write({ [GROUP_PARAM]: group === 'treatment' ? group : null }),
    setSpread: (spread) => write({ band: spread === 'sd' ? null : spread }),
    removeRun: (runId) => setRuns(selectedRunIds.filter((id) => id !== runId)),
    setMetrics: (codes) =>
      write({
        [METRICS_PARAM]: [...new Set(codes)].join(',') || null,
        // A hand-picked set is not "show everything"; the two cannot both be in force.
        [SHOW_ALL_PARAM]: null,
      }),
    setPreset: (preset) =>
      write({
        [PRESET_PARAM]: preset === DEFAULT_METRIC_PRESET ? null : preset,
        // Choosing a preset is choosing its metrics, so the pinned list goes with it.
        [METRICS_PARAM]: null,
        [SHOW_ALL_PARAM]: null,
      }),
    setShowAll: (showAll) =>
      write({ [SHOW_ALL_PARAM]: showAll ? '1' : null, [METRICS_PARAM]: null }),
    setShowInvalidated: (showInvalidated) =>
      write({ [INVALIDATED_PARAM]: showInvalidated ? '1' : null }),
    setAlignment: (alignment, occurrence) =>
      write({
        [ALIGN_PARAM]: alignment === DEFAULT_COMPARE_ALIGNMENT ? null : alignment,
        ...(alignment === 'clock' || params.group === 'run' ? { [GROUP_PARAM]: null } : {}),
        [OCCURRENCE_PARAM]: occurrence === undefined ? null : String(occurrence),
      }),
    setViewMode: (mode) => write({ [VIEW_PARAM]: mode === 'grid' ? null : mode }),
    setUnits: (units) => write({ [UNITS_PARAM]: units === 'strict' ? null : units }),
    setColumns: (next) => write({ [COLUMNS_PARAM]: serializeCompareColumns(next) || null }),
    restore: (next) =>
      write({
        ...(next.selectedRunIds ? { [RUNS_PARAM]: next.selectedRunIds.join(',') || null } : {}),
        [METRICS_PARAM]: next.selectedMetrics ? next.selectedMetrics.join(',') || null : null,
        [PRESET_PARAM]: next.preset && next.preset !== DEFAULT_METRIC_PRESET ? next.preset : null,
        [GROUP_PARAM]: next.group === 'treatment' ? next.group : null,
        [ALIGN_PARAM]:
          next.alignment && next.alignment !== DEFAULT_COMPARE_ALIGNMENT ? next.alignment : null,
        [OCCURRENCE_PARAM]: next.occurrence === undefined ? null : String(next.occurrence),
        [SHOW_ALL_PARAM]: null,
      }),
  };
}
