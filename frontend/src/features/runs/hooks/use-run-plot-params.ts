'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useMemo } from 'react';
import type { RunTimeAxisMode } from '@/components/charts/metric-panel-option';
import {
  DEFAULT_METRIC_PRESET,
  type MetricPresetId,
  parseMetricPreset,
} from '@/features/runs/lib/metric-presets';

/** Panels is the default; Overlay is the exception, and says so in its own header. */
export type RunPlotLayoutMode = 'panels' | 'overlay';

export interface RunPlotParams {
  preset: MetricPresetId;
  /** The plotted codes, or null when the grid is following the preset. */
  metrics: readonly string[] | null;
  xMode: RunTimeAxisMode;
  layoutMode: RunPlotLayoutMode;
  showAll: boolean;
  /** Select a preset, and drop any hand-picked metrics that were overriding it. */
  setPreset: (preset: MetricPresetId) => void;
  /** Pin an explicit set of codes. Written whenever a chip is added or removed. */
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

/**
 * What the Data tab is showing, addressed in the URL.
 *
 * A run page is something people paste to each other — "look at pH on this run" is a link,
 * not a set of instructions — so the preset, the plotted metrics, the x-axis mode and the
 * layout all live in the query string beside `?tab=`.
 *
 * `replace`, not `push`, for the same reason tab selection uses it: a reader flicking
 * between Elapsed h and Clock time is not walking a history they want to walk back.
 * Defaults are written as absence, so the shortest URL is the default view.
 */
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
  // Memoised on the raw parameter, which is a string: a fresh array here reaches the
  // panels as a fresh `chart` prop, and `echarts-for-react` answers that by disposing and
  // re-creating every instance on the page.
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
        // Choosing a preset is choosing its metrics, so the pinned list goes with it.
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
        // "Show all" is not a hand-picked set; turning it off returns to the preset.
        [METRICS_PARAM]: null,
      }),
  };
}
