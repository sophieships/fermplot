import type { EChartsInstance } from 'echarts-for-react';
import { useLayoutEffect, useRef } from 'react';
import type { MetricPanelOption } from './metric-panel-option';

interface SavedZoom {
  start: number;
  end: number;
  xDomain: readonly [number, number];
}

// ECharts resets zoom when notMerge replaces the option. Read the old window in the
// layout cleanup and restore it before paint only if the time axis still matches.
export function useChartZoom(
  instance: EChartsInstance | null,
  option: MetricPanelOption,
  xDomain: readonly [number, number],
  window?: readonly [number, number] | null
) {
  const savedZoomRef = useRef<SavedZoom | null>(null);
  useLayoutEffect(() => {
    if (!instance) return;
    if (window !== undefined) {
      // Replacing the option mid-drag ends the gesture. Only restore a controlled
      // window when a refresh or an explicit reset has changed the live axis.
      const zoom = (
        instance.getOption().dataZoom as { startValue?: number; endValue?: number }[] | undefined
      )?.[0];
      if (!zoom) return;
      const [startValue, endValue] = window ?? xDomain;
      if (zoom.startValue !== startValue || zoom.endValue !== endValue) {
        instance.dispatchAction({ type: 'dataZoom', startValue, endValue }, { silent: true });
      }
      return;
    }
    const saved = savedZoomRef.current;
    if (
      saved &&
      saved.xDomain[0] === xDomain[0] &&
      saved.xDomain[1] === xDomain[1] &&
      (saved.start > 0 || saved.end < 100)
    ) {
      instance.dispatchAction({ type: 'dataZoom', start: saved.start, end: saved.end });
    }
    return () => {
      if (instance.isDisposed()) return;
      const zoom = (
        instance.getOption()?.dataZoom as { start?: number; end?: number }[] | undefined
      )?.[0];
      savedZoomRef.current = zoom
        ? { start: zoom.start ?? 0, end: zoom.end ?? 100, xDomain }
        : null;
    };
  }, [option, xDomain, instance, window]);
}
