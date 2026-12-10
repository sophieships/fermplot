import type { ECharts } from 'echarts/core';

type CursorTarget = Pick<ECharts, 'convertToPixel' | 'dispatchAction'>;

/** Draws the chart's cursor at `hours`, or hides it. `y` is any height inside the grid. */
export function showChartCursor(instance: CursorTarget, hours: number | null, y: number): void {
  if (hours === null) {
    instance.dispatchAction({ type: 'updateAxisPointer', currTrigger: 'leave' }, { silent: true });
    return;
  }
  // `x` and `y` must name a point inside the grid or ECharts hides the pointer; the value
  // itself comes from `axesInfo`. Silent, so the linked group does not re-dispatch it.
  instance.dispatchAction(
    {
      type: 'updateAxisPointer',
      x: instance.convertToPixel({ xAxisIndex: 0 }, hours),
      y,
      axesInfo: [{ axisDim: 'x', axisIndex: 0, value: hours }],
    },
    { silent: true }
  );
}
