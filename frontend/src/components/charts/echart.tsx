'use client';

import type { EChartsInstance } from 'echarts-for-react';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import type { EChartsReactProps } from 'echarts-for-react/lib/types';
import { useCallback, useRef } from 'react';

/** `echarts-for-react` that leaves props alone until the chart it keeps is ready. */
export function EChart({ onChartReady, ...props }: EChartsReactProps) {
  // Before then the wrapper holds a throwaway chart; a `setOption` on it fires `finished`,
  // which disposes it, and the wrapper then calls `hideLoading` on it. The kept chart is
  // built from the props current when it is ready, so none is lost.
  const readyRef = useRef(false);
  const onChartReadyRef = useRef(onChartReady);
  onChartReadyRef.current = onChartReady;
  const shouldSetOption = useCallback(() => readyRef.current, []);
  const ready = useCallback((instance: EChartsInstance) => {
    readyRef.current = true;
    onChartReadyRef.current?.(instance);
  }, []);

  return <ReactEChartsCore {...props} shouldSetOption={shouldSetOption} onChartReady={ready} />;
}
