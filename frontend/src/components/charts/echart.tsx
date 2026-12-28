import type { EChartsInstance } from 'echarts-for-react';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import type { EChartsReactProps } from 'echarts-for-react/lib/types';
import { useCallback, useRef, type WheelEvent } from 'react';

// ECharts cancels wheel events before dataZoom checks modifiers. Keep plain scrolling
// out of ECharts, but let it handle Shift+wheel and trackpad pinches (Ctrl+wheel).
function handleWheelCapture(event: WheelEvent<HTMLDivElement>) {
  if (!event.shiftKey && !event.ctrlKey) event.stopPropagation();
}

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

  return (
    <ReactEChartsCore
      {...props}
      shouldSetOption={shouldSetOption}
      onChartReady={ready}
      onWheelCapture={handleWheelCapture}
    />
  );
}
