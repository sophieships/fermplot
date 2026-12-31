import type { ScatterSeriesOption } from 'echarts/charts';
import { isolatedPoints } from '@/lib/chart-rules';
import type { FlaggedPoint } from './flagged-markers';

export const LINE_SYMBOL_SIZE_PX = 6;

/** A passive marker for each isolated reading that has no quality marker already. */
export function isolatedPointSeries(
  points: readonly [number, number | null][],
  style: Pick<ScatterSeriesOption, 'id' | 'name' | 'symbol' | 'yAxisIndex'> & { color: string },
  flaggedPoints: readonly FlaggedPoint[]
): (ScatterSeriesOption & { decoration: true })[] {
  const isolated = isolatedPoints(points);
  if (isolated.length === 0) return [];
  const flagged = new Set(flaggedPoints.map(({ hours, value }) => `${hours}:${value}`));
  const data = isolated.filter(([hours, value]) => !flagged.has(`${hours}:${value}`));
  if (data.length === 0) return [];
  const { color, ...series } = style;
  return [
    {
      type: 'scatter',
      decoration: true,
      symbol: 'circle',
      ...series,
      data,
      symbolSize: LINE_SYMBOL_SIZE_PX,
      silent: true,
      tooltip: { show: false },
      itemStyle: { color, opacity: 1 },
    },
  ];
}
