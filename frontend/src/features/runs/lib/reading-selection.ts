import type { EChartsInstance } from 'echarts-for-react';
import type { ChartWindow } from '@/components/charts/chart-window';
import type { Censoring } from '@/lib/api/endpoints/samples';
import { isLogDrawable } from '@/lib/chart-rules';
import type { Quality } from '@/lib/validation/common.schema';
import type { ObservationOrigin } from '@/lib/validation/series.schema';
import type { MetricPanelSpec } from '../components/metric-panel-grid';

export interface MetricTableRow {
  observationOrigin: ObservationOrigin;
  hours: number;
  value: number | null;
  quality?: Quality;
  censoring?: Censoring;
  reported?: { value: number; unit: string | null };
}

export function tableRows(panel: MetricPanelSpec): MetricTableRow[] {
  if (panel.points.length > 0) {
    return panel.points.map(([hours, value], index) => ({
      observationOrigin: panel.observationOrigins[index],
      hours,
      value,
      quality: panel.qualities[index],
    }));
  }
  return panel.assayPoints.map((point, index) => ({
    observationOrigin: panel.observationOrigins[index],
    hours: point.hours,
    value: point.value,
    quality: point.quality,
    censoring: point.censoring,
    reported: point.reported,
  }));
}

export function readingChannels(
  axes: MetricPanelSpec[][],
  log: (panel: MetricPanelSpec, axis: number) => boolean
) {
  return axes.flatMap((panels, axis) =>
    panels.map((panel) => {
      const positive = log(panel, axis);
      const rows = tableRows(panel).filter(
        ({ value }) => value !== null && (!positive || isLogDrawable(value))
      );
      return { panel, axis, rows };
    })
  );
}

export type Channel = ReturnType<typeof readingChannels>[number];
export type Selection = { channel: Channel; index: number };

export function firstAt(rows: MetricTableRow[], hours: number, exclusive = false) {
  let low = 0;
  let high = rows.length;
  while (low < high) {
    const mid = (low + high) >>> 1;
    if (rows[mid].hours < hours || (exclusive && rows[mid].hours === hours)) low = mid + 1;
    else high = mid;
  }
  return low;
}

export function nearestIndex(rows: MetricTableRow[], hours: number) {
  const next = firstAt(rows, hours);
  if (!next) return 0;
  return next === rows.length || hours - rows[next - 1].hours <= rows[next].hours - hours
    ? next - 1
    : next;
}

export function pickReading(
  chart: EChartsInstance,
  channels: Channel[],
  [start, end]: ChartWindow,
  x: number,
  y: number
): Selection | null {
  if (!chart.containPixel({ gridIndex: 0 }, [x, y])) return null;
  const hoursAt = (px: number) => Number(chart.convertFromPixel({ xAxisIndex: 0 }, px));
  const left = Math.max(start, hoursAt(x - 22));
  const right = Math.min(end, hoursAt(x + 22));
  let best: Selection | null = null;
  let distance = 22;
  // A narrow spike and its neighbors can occupy the same pixel column.
  for (const channel of channels) {
    const { rows, axis } = channel;
    for (let i = firstAt(rows, left); i < rows.length && rows[i].hours <= right; i++) {
      const row = rows[i];
      const dx = Number(chart.convertToPixel({ xAxisIndex: 0 }, row.hours)) - x;
      const dy = Number(chart.convertToPixel({ yAxisIndex: axis }, row.value!)) - y;
      const pixels = Math.hypot(dx, dy);
      if (pixels <= distance) {
        distance = pixels;
        best = { channel, index: i };
      }
    }
  }
  return best;
}
