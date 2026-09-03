'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useMemo } from 'react';
import type { RunTimeAxisMode } from '@/components/charts/metric-panel-option';
import {
  DEFAULT_METRIC_PRESET,
  type MetricPresetId,
  parseMetricPreset,
} from '@/features/runs/lib/metric-presets';

export type RunPlotLayoutMode = 'panels' | 'overlay';

export interface RunPlotParams {
  preset: MetricPresetId;
  metrics: readonly string[] | null;
  xMode: RunTimeAxisMode;
  layoutMode: RunPlotLayoutMode;
  showAll: boolean;
  setPreset: (preset: MetricPresetId) => void;
  setMetrics: (codes: readonly string[]) => void;
  setXMode: (mode: RunTimeAxisMode) => void;
  setLayoutMode: (mode: RunPlotLayoutMode) => void;
  setShowAll: (showAll: boolean) => void;
}

const METRICS_PARAM = 'metrics';
const PRESET_PARAM = 'preset';
const X_PARAM = 'x';
const LAYOUT_PARAM = 'layout';
const SHOW_ALL_PARAM = 'all';

function parseXMode(value: string | null): RunTimeAxisMode {
  return value === 'clock' ? 'clock' : 'relative';
}

function parseLayoutMode(value: string | null): RunPlotLayoutMode {
  return value === 'overlay' ? 'overlay' : 'panels';
}

// `replace`, not `push`: flicking between Elapsed h and Clock time is not a history to walk back.
export function useRunPlotParams(runId: string): RunPlotParams {
  const router = useRouter();
  const searchParams = useSearchParams();

  const write = useCallback(
    (changes: Record<string, string | null>) => {
      const next = new URLSearchParams(searchParams.toString());
      for (const [key, value] of Object.entries(changes)) {
        if (value === null) next.delete(key);
        else next.set(key, value);
      }
      const query = next.toString();
      router.replace(query ? `/runs/${runId}?${query}` : `/runs/${runId}`);
    },
    [router, runId, searchParams]
  );

  const metricsParam = searchParams.get(METRICS_PARAM);
  // Memoised on the raw string: a fresh array reaches the panels as a fresh `chart` prop and
  // `echarts-for-react` disposes and re-creates every instance on the page.
  const metrics = useMemo(
    () => (metricsParam === null ? null : metricsParam.split(',').filter(Boolean)),
    [metricsParam]
  );

  return {
    preset: parseMetricPreset(searchParams.get(PRESET_PARAM)),
    metrics,
    xMode: parseXMode(searchParams.get(X_PARAM)),
    layoutMode: parseLayoutMode(searchParams.get(LAYOUT_PARAM)),
    showAll: searchParams.get(SHOW_ALL_PARAM) === '1',
    setPreset: (preset) =>
      write({
        [PRESET_PARAM]: preset === DEFAULT_METRIC_PRESET ? null : preset,
        [METRICS_PARAM]: null,
        [SHOW_ALL_PARAM]: null,
      }),
    setMetrics: (codes) =>
      write({
        [METRICS_PARAM]: codes.join(','),
        [SHOW_ALL_PARAM]: null,
      }),
    setXMode: (mode) => write({ [X_PARAM]: mode === 'relative' ? null : mode }),
    setLayoutMode: (mode) => write({ [LAYOUT_PARAM]: mode === 'panels' ? null : mode }),
    setShowAll: (showAll) =>
      write({
        [SHOW_ALL_PARAM]: showAll ? '1' : null,
        [METRICS_PARAM]: null,
      }),
  };
}
