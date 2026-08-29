export type ChartWindow = [startHours: number, endHours: number];

export interface DataZoomEvent {
  start?: number;
  end?: number;
  startValue?: number;
  endValue?: number;
  batch?: DataZoomEvent[];
}

/** Turn ECharts' value-or-percent zoom payload into one inclusive hours window. */
export function dataZoomWindow(event: DataZoomEvent, domain: ChartWindow): ChartWindow | null {
  const source = event.batch?.[0] ?? event;
  let start = source.startValue;
  let end = source.endValue;
  if (start === undefined || end === undefined) {
    if (source.start === undefined || source.end === undefined) return null;
    const span = domain[1] - domain[0];
    start = domain[0] + (span * source.start) / 100;
    end = domain[0] + (span * source.end) / 100;
  }
  if (!Number.isFinite(start) || !Number.isFinite(end) || start > end) return null;
  const epsilon = Math.max(Math.abs(domain[1] - domain[0]) * 1e-9, Number.EPSILON);
  if (Math.abs(start - domain[0]) <= epsilon && Math.abs(end - domain[1]) <= epsilon) {
    return null;
  }
  return [start, end];
}
