'use client';

import { useMemo } from 'react';
import { useChartTheme } from '@/lib/chart-theme';
import { numericExtent } from '@/lib/numeric-extent';
import { summaryUnavailableLabel } from '../lib/summary-availability';
import type {
  RunSummaryUnavailableReason,
  RunSummarySparkline,
} from '@/lib/validation/run-summaries.schema';

const WIDTH = 40;
const HEIGHT = 16;
const STROKE = 1.5;

interface RunSparklineProps {
  sparkline?: RunSummarySparkline | null;
  loading: boolean;
  seriesCount: number;
  unavailableReason: RunSummaryUnavailableReason | null;
  metricName?: string;
  unit?: string | null;
}

// Not a chart library: fifty rows would be fifty ECharts instances and canvases for a
// 40px mark. A test asserts the canvas count.
export function RunSparkline({
  sparkline,
  loading,
  metricName,
  unit,
  seriesCount,
  unavailableReason,
}: RunSparklineProps) {
  const theme = useChartTheme();

  const points = useMemo(() => {
    if (!sparkline || sparkline.values.length === 0) return null;
    const { times, values } = sparkline;
    const timeMin = times[0];
    const timeMax = times[times.length - 1];
    const timeSpan = timeMax - timeMin || 1;
    const extent = numericExtent(values);
    if (!extent) return null;
    const [valueMin, valueMax] = extent;
    const valueSpan = valueMax - valueMin || 1;
    const flat = valueMax === valueMin;
    return values
      .map((value, index) => {
        const x = ((times[index] - timeMin) / timeSpan) * WIDTH;
        const y = flat
          ? HEIGHT / 2
          : HEIGHT - STROKE / 2 - ((value - valueMin) / valueSpan) * (HEIGHT - STROKE);
        return `${x.toFixed(2)},${y.toFixed(2)}`;
      })
      .join(' ');
  }, [sparkline]);

  if (loading && !sparkline) {
    return <span className="bg-muted block h-4 w-10 rounded" aria-hidden="true" />;
  }
  if (unavailableReason) {
    const label = summaryUnavailableLabel(unavailableReason, seriesCount);
    return (
      <span className="text-xs text-muted-foreground" title={label} aria-label={label}>
        {unavailableReason === 'multiple_series' ? `${seriesCount} series` : 'Withheld'}
      </span>
    );
  }
  if (!points) {
    return (
      <span
        className="text-muted-foreground"
        title={metricName ? `No ${metricName} recorded for this run.` : 'No trend recorded.'}
      >
        —
      </span>
    );
  }

  return (
    <svg
      width={WIDTH}
      height={HEIGHT}
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      fill="none"
      className="block"
      role="img"
      aria-label={
        metricName
          ? `${metricName}${unit ? ` in ${unit}` : ''} trend over ${sparkline?.original_point_count ?? 0} readings`
          : 'Metric trend'
      }
    >
      <polyline
        points={points}
        stroke={theme.series[0]}
        strokeWidth={STROKE}
        strokeLinejoin="round"
        strokeLinecap="round"
      />
    </svg>
  );
}
