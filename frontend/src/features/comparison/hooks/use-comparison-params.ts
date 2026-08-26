'use client';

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

/**
 * What Compare is showing, addressed in the URL.
 *
 * A cohort is something people send each other — "these six runs, lined up at induction"
 * is a link — so every choice on the screen lives in the query string and every default
 * is written as absence. The shortest URL is the default view: six runs, Growth, Grid,
 * aligned to inoculation, strict units.
 */

/** Grid is the default: one panel per metric is the reading, Overlay is the exception. */
export type ComparisonViewMode = 'grid' | 'overlay';

/**
 * How a metric whose runs disagree on the unit is handled.
 *
 * Strict is the default because a cohort's whole promise is that the panels are
 * comparable, and a run reporting cells/mL against a panel of 10⁶ cells/mL is a curve two
 * orders of magnitude off that would flatten every other run into the axis.
 */
export type UnitReconciliation = 'strict' | 'warn';

export interface ComparisonParams {
  selectedRunIds: string[];
  /** Hand-picked metric codes, or null when the grid is following the preset. */
  selectedMetrics: string[] | null;
  preset: MetricPresetId;
  showAll: boolean;
  alignment: CompareAlignment;
  viewMode: ComparisonViewMode;
  units: UnitReconciliation;
  columns: CompareColumn[];
}

const RUNS_PARAM = 'runs';
const METRICS_PARAM = 'metrics';
const PRESET_PARAM = 'preset';
const SHOW_ALL_PARAM = 'all';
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
  /** Replace the cohort wholesale — what the Add-runs sheet applies on Add. */
  setRuns: (runIds: readonly string[]) => void;
  removeRun: (runId: string) => void;
  /** Pin an explicit metric set. Written whenever a chip is added or removed. */
  setMetrics: (codes: readonly string[]) => void;
  setPreset: (preset: MetricPresetId) => void;
  setShowAll: (showAll: boolean) => void;
  setAlignment: (alignment: CompareAlignment) => void;
  setViewMode: (mode: ComparisonViewMode) => void;
  setUnits: (units: UnitReconciliation) => void;
  setColumns: (columns: readonly CompareColumn[]) => void;
  /** Reopen a saved cohort: runs, metrics and alignment in one history entry. */
  restore: (params: Partial<ComparisonParams>) => void;
}

export function useComparisonParams(): ComparisonParamsApi {
  const router = useRouter();
  const searchParams = useSearchParams();

  const metricsParam = searchParams.get(METRICS_PARAM);
  const runsParam = searchParams.get(RUNS_PARAM);
  const columnsParam = searchParams.get(COLUMNS_PARAM);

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
      for (const [key, value] of Object.entries(changes)) {
        if (value === null || value === '') next.delete(key);
        else next.set(key, value);
      }
      const query = next.toString();
      // `replace`, not `push`: flicking between Grid and Overlay is not a history the
      // reader wants to walk back one step at a time.
      router.replace(query ? `/analytics/compare?${query}` : '/analytics/compare');
    },
    [router, searchParams]
  );

  const params: ComparisonParams = {
    selectedRunIds,
    selectedMetrics,
    preset: parseMetricPreset(searchParams.get(PRESET_PARAM)),
    showAll: searchParams.get(SHOW_ALL_PARAM) === '1',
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
