'use client';

import { useMemo } from 'react';
import { useChartTheme } from '@/lib/chart-theme';
import { numericExtent } from '@/lib/numeric-extent';
import type { RunSummarySparkline } from '@/lib/validation/runs.schema';

/** The mark's box, from the runs-list spec: 40 x 16, stroke 1.5. */
const WIDTH = 40;
const HEIGHT = 16;
const STROKE = 1.5;

interface RunSparklineProps {
  sparkline?: RunSummarySparkline | null;
  loading: boolean;
  /** What the mark is a trend *of*, for the accessible summary. */
  metricName?: string;
  /** The metric's unit, which a mark with no axis can only state in its name. */
  unit?: string | null;
}

/**
 * One run's headline metric as an inline `<svg>` polyline.
 *
 * Deliberately not a chart library: fifty rows would mean fifty ECharts instances, fifty
 * canvases and fifty resize observers, for a mark 40px wide with no axes, no tooltip and
 * no interaction. A test asserts the row count and the canvas count separately.
 *
 * Always `--chart-1`. One series means slot 1, and the colour never encodes run identity —
 * fifty differently coloured sparklines would claim a categorical scale that does not
 * exist. The metric columns beside it are the mark's text alternative.
 */
export function RunSparkline({ sparkline, loading, metricName, unit }: RunSparklineProps) {
  const theme = useChartTheme();

  const points = useMemo(() => {
    if (!sparkline || sparkline.values.length === 0) return null;
    const { times, values } = sparkline;
    const timeMin = times[0];
    const timeMax = times[times.length - 1];
    const timeSpan = timeMax - timeMin || 1;
    // `numericExtent`, not `Math.min(...values)`: the spread passes every element as an
    // argument, and this codebase takes an extent one way (`lib/numeric-extent.ts`).
    const extent = numericExtent(values);
    if (!extent) return null;
    const [valueMin, valueMax] = extent;
    // A flat series is drawn on the middle line rather than on the floor: a run whose
    // metric never moved has not bottomed out.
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
