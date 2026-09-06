'use client';

import { parseComparisonSnapshot, type ComparisonSnapshot } from '../lib/comparison-provenance';
import { useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useMemo } from 'react';
import {
  type CompareAlignment,
  DEFAULT_COMPARE_ALIGNMENT,
  parseCompareAlignment,
} from '@/features/comparison/lib/compare-alignment';
import {
  type CompareColumn,
  parseCompareColumns,
  serializeCompareColumns,
} from '@/features/comparison/lib/compare-summary';
import {
  DEFAULT_METRIC_PRESET,
  type MetricPresetId,
  parseMetricPreset,
} from '@/features/runs/lib/metric-presets';

export type ComparisonViewMode = 'grid' | 'overlay';

export type UnitReconciliation = 'strict' | 'warn';

export interface ComparisonParams {
  selectedRunIds: string[];
  selectedMetrics: string[] | null;
  preset: MetricPresetId;
  showAll: boolean;
  showInvalidated: boolean;
  alignment: CompareAlignment;
  viewMode: ComparisonViewMode;
  units: UnitReconciliation;
  columns: CompareColumn[];
  snapshot?: ComparisonSnapshot;
}

const RUNS_PARAM = 'runs';
const METRICS_PARAM = 'metrics';
const PRESET_PARAM = 'preset';
const SHOW_ALL_PARAM = 'all';
const INVALIDATED_PARAM = 'invalidated';
const ALIGN_PARAM = 'align';
const VIEW_PARAM = 'view';
const UNITS_PARAM = 'units';
const COLUMNS_PARAM = 'cols';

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

function parseViewMode(value: string | null): ComparisonViewMode {
  return value === 'overlay' ? 'overlay' : 'grid';
}

function parseUnits(value: string | null): UnitReconciliation {
  return value === 'warn' ? 'warn' : 'strict';
}

export interface ComparisonParamsApi extends ComparisonParams {
  setRuns: (runIds: readonly string[]) => void;
  removeRun: (runId: string) => void;
  setMetrics: (codes: readonly string[]) => void;
  setPreset: (preset: MetricPresetId) => void;
  setShowAll: (showAll: boolean) => void;
  setShowInvalidated: (showInvalidated: boolean) => void;
  setAlignment: (alignment: CompareAlignment) => void;
  setViewMode: (mode: ComparisonViewMode) => void;
  setUnits: (units: UnitReconciliation) => void;
  setColumns: (columns: readonly CompareColumn[]) => void;
  restore: (params: Partial<ComparisonParams>) => void;
}

export function useComparisonParams(): ComparisonParamsApi {
  const router = useRouter();
  const searchParams = useSearchParams();

  const metricsParam = searchParams.get(METRICS_PARAM);
  const runsParam = searchParams.get(RUNS_PARAM);
  const columnsParam = searchParams.get(COLUMNS_PARAM);
  const snapshotParam = searchParams.get('snapshot');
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
    (changes: Record<string, string | null>) => {
      const next = new URLSearchParams(searchParams.toString());
      if ([RUNS_PARAM, METRICS_PARAM, PRESET_PARAM, SHOW_ALL_PARAM, ALIGN_PARAM, INVALIDATED_PARAM].some((key) => key in changes)) next.delete('snapshot');
      for (const [key, value] of Object.entries(changes)) {
        if (value === null || value === '') next.delete(key);
        else next.set(key, value);
      }
      const query = next.toString();
      // `replace`, not `push`: switching Grid and Overlay is not a history step.
      router.replace(query ? `/analytics/compare?${query}` : '/analytics/compare');
    },
    [router, searchParams]
  );

  const params: ComparisonParams = {
    selectedRunIds,
    selectedMetrics,
    snapshot,
    preset: parseMetricPreset(searchParams.get(PRESET_PARAM)),
    showAll: searchParams.get(SHOW_ALL_PARAM) === '1',
    showInvalidated: searchParams.get(INVALIDATED_PARAM) === '1',
    alignment: parseCompareAlignment(searchParams.get(ALIGN_PARAM)),
    viewMode: parseViewMode(searchParams.get(VIEW_PARAM)),
    units: parseUnits(searchParams.get(UNITS_PARAM)),
    columns,
  };

  const setRuns = useCallback(
    (runIds: readonly string[]) => write({ [RUNS_PARAM]: [...new Set(runIds)].join(',') }),
    [write]
  );

  return {
    ...params,
    setRuns,
    removeRun: (runId) => setRuns(selectedRunIds.filter((id) => id !== runId)),
    setMetrics: (codes) =>
      write({
        [METRICS_PARAM]: [...new Set(codes)].join(','),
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
    setAlignment: (alignment) =>
      write({ [ALIGN_PARAM]: alignment === DEFAULT_COMPARE_ALIGNMENT ? null : alignment }),
    setViewMode: (mode) => write({ [VIEW_PARAM]: mode === 'grid' ? null : mode }),
    setUnits: (units) => write({ [UNITS_PARAM]: units === 'strict' ? null : units }),
    setColumns: (next) => write({ [COLUMNS_PARAM]: serializeCompareColumns(next) }),
    restore: (next) =>
      write({
        ...(next.selectedRunIds ? { [RUNS_PARAM]: next.selectedRunIds.join(',') } : {}),
        [METRICS_PARAM]: next.selectedMetrics ? next.selectedMetrics.join(',') : null,
        [PRESET_PARAM]: next.preset && next.preset !== DEFAULT_METRIC_PRESET ? next.preset : null,
        [ALIGN_PARAM]:
          next.alignment && next.alignment !== DEFAULT_COMPARE_ALIGNMENT ? next.alignment : null,
        [SHOW_ALL_PARAM]: null,
      }),
  };
}
