import { LineChart } from 'echarts/charts';
import { GridComponent, TooltipComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { EChart } from '@/components/charts/echart';
import { baseSeries, baseValueAxis, CHART_ANIMATION } from '@/lib/chart-rules';
import { useChartTheme } from '@/lib/chart-theme';
import { formatMeasurement, formatMeasurementValue } from '@/lib/format-measurement';
import { reasonLabel } from '@/lib/results-display';
import type { ClosureEndpoint } from '../lib/closure-result';

echarts.use([LineChart, GridComponent, TooltipComponent, CanvasRenderer]);

export function ClosureThroughRunChart({ endpoints }: { endpoints: ClosureEndpoint[] }) {
  const theme = useChartTheme();
  const points = endpoints.map(({ end_hours, totals }): [number, number | null] => [
    end_hours,
    'closure' in totals ? totals.closure : null,
  ]);
  const labels = endpoints.map(({ totals }) => {
    if ('reason' in totals) return reasonLabel(totals.reason);
    return totals.closure_withheld ? 'Ratio withheld' : formatMeasurementValue(totals.closure);
  });
  return (
    <figure>
      <figcaption className="text-sm font-medium">Closure by shared time</figcaption>
      <div aria-hidden="true">
        <EChart
          echarts={echarts}
          style={{ height: 160, width: '100%' }}
          option={{
            animation: CHART_ANIMATION,
            color: theme.series[0],
            grid: { left: 56, right: 28, top: 12, bottom: 30 },
            xAxis: {
              ...baseValueAxis(),
              axisLabel: {
                color: theme.foreground,
                formatter: (value: number) => formatMeasurement(value, 'h'),
              },
            },
            yAxis: {
              ...baseValueAxis(),
              axisLabel: { color: theme.foreground, formatter: formatMeasurementValue },
              splitLine: { lineStyle: { color: theme.grid } },
            },
            tooltip: {
              trigger: 'axis',
              confine: true,
              extraCssText:
                'max-width: min(100%, 360px); white-space: normal; overflow-wrap: anywhere;',
              valueFormatter: (_value: unknown, dataIndex: number) => labels[dataIndex],
            },
            series: [{ ...baseSeries(), name: 'Closure ratio', type: 'line', data: points }],
          }}
        />
      </div>
      <ul className="sr-only">
        {points.map(([time], index) => (
          <li key={time}>
            {formatMeasurement(time, 'h')} · {labels[index]}
          </li>
        ))}
      </ul>
    </figure>
  );
}
