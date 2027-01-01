import { getRouteApi } from '@tanstack/react-router';
import { useMemo } from 'react';
import type { RunTimeAxisMode, YAxisScale } from '@/components/charts/metric-panel-option';
import { useQueryWriter } from '@/hooks/use-query-writer';
import {
  METRICS_PARAM,
  type MetricPresetId,
  PRESET_PARAM,
  parseMetricPreset,
  SHOW_ALL_PARAM,
} from '@/lib/metric-presets';
import { type PointAddress, PointAddressSchema } from '@/lib/validation/curation.schema';

const runRoute = getRouteApi('/_dashboard/runs/$id');

export type RunPlotLayoutMode = 'panels' | 'overlay';

export interface RunPlotParams {
  preset: MetricPresetId;
  metrics: readonly string[] | null;
  xMode: RunTimeAxisMode;
  layoutMode: RunPlotLayoutMode;
  showAll: boolean;
  pointHour: number | null;
  pointCell: PointAddress | undefined;
  showInvalidated: boolean;
  /** Metric codes drawn on a log10 y axis; absent from the set means linear (#803). */
  logMetrics: ReadonlySet<string>;
  setPreset: (preset: MetricPresetId) => void;
  setMetrics: (codes: readonly string[]) => void;
  setXMode: (mode: RunTimeAxisMode) => void;
  setLayoutMode: (mode: RunPlotLayoutMode) => void;
  setShowAll: (showAll: boolean) => void;
  setShowInvalidated: (showInvalidated: boolean) => void;
  clearPoint: () => void;
  setMetricScale: (codes: readonly string[], scale: YAxisScale) => void;
}

const X_PARAM = 'x';
const LAYOUT_PARAM = 'layout';
const LOG_PARAM = 'log';
const CLEAR_POINT = { point: null, source: null, column: null, row: null };

function parseXMode(value: string | undefined): RunTimeAxisMode {
  return value === 'clock' ? 'clock' : 'relative';
}

function parseLayoutMode(value: string | undefined): RunPlotLayoutMode {
  return value === 'overlay' ? 'overlay' : 'panels';
}

// `replace`, not `push`: flicking between Elapsed h and Clock time is not a history to walk back.
export function useRunPlotParams(): RunPlotParams {
  const search = runRoute.useSearch();
  const write = useQueryWriter();

  const metricsParam = search[METRICS_PARAM] ?? null;
  // Memoised on the raw string: a fresh array reaches the panels as a fresh `chart` prop and
  // `echarts-for-react` disposes and re-creates every instance on the page.
  const metrics = useMemo(
    () => (metricsParam === null ? null : metricsParam.split(',').filter(Boolean)),
    [metricsParam]
  );

  const logParam = search[LOG_PARAM] ?? null;
  // Memoised on the raw string for the same reason `metrics` is: the grid's chart memo
  // depends on this Set, and a fresh one per render re-creates every ECharts instance.
  const logMetrics = useMemo(
    () => new Set(logParam === null ? [] : logParam.split(',').filter(Boolean)),
    [logParam]
  );
  const pointHour = search.point?.trim() ? Number(search.point) : NaN;
  const pointCell = PointAddressSchema.safeParse({
    data_source_id: search.source,
    column_name: search.column,
    row_index: search.row?.trim() ? Number(search.row) : NaN,
  }).data;

  return {
    preset: parseMetricPreset(search[PRESET_PARAM] ?? null),
    metrics,
    xMode: parseXMode(search[X_PARAM]),
    layoutMode: parseLayoutMode(search[LAYOUT_PARAM]),
    showAll:
      search[SHOW_ALL_PARAM] === '1' ||
      (metrics === null && search[PRESET_PARAM] == null && search[SHOW_ALL_PARAM] == null),
    pointHour: Number.isFinite(pointHour) && metrics?.length === 1 ? pointHour : null,
    pointCell,
    showInvalidated: search.invalidated === '1',
    logMetrics,
    setPreset: (preset) =>
      write({
        [PRESET_PARAM]: preset,
        [METRICS_PARAM]: null,
        [SHOW_ALL_PARAM]: null,
        ...CLEAR_POINT,
      }),
    setMetrics: (codes) =>
      write({
        [METRICS_PARAM]: codes.join(','),
        [SHOW_ALL_PARAM]: null,
        ...CLEAR_POINT,
      }),
    setXMode: (mode) => write({ [X_PARAM]: mode === 'relative' ? null : mode }),
    setLayoutMode: (mode) => write({ [LAYOUT_PARAM]: mode === 'panels' ? null : mode }),
    setShowAll: (showAll) =>
      write({
        [SHOW_ALL_PARAM]: showAll ? '1' : '0',
        [METRICS_PARAM]: null,
        ...CLEAR_POINT,
      }),
    setShowInvalidated: (showInvalidated) => write({ invalidated: showInvalidated ? '1' : null }),
    clearPoint: () => write(CLEAR_POINT),
    // Not cleared by the preset, the chips or Show all: this is a preference keyed by metric
    // code, and a metric brought back should return on the scale the reader last chose.
    setMetricScale: (codes, scale) => {
      const next = new Set(logMetrics);
      for (const code of codes) {
        if (scale === 'log') next.add(code);
        else next.delete(code);
      }
      write({ [LOG_PARAM]: next.size > 0 ? [...next].join(',') : null });
    },
  };
}
