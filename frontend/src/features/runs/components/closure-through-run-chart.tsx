import { LineChart } from 'echarts/charts';
import { GridComponent, MarkLineComponent, TooltipComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { EChart } from '@/components/charts/echart';
import { baseSeries, baseValueAxis, CHART_ANIMATION } from '@/lib/chart-rules';
import { useChartTheme } from '@/lib/chart-theme';
import { formatMeasurement, formatTickValue } from '@/lib/format-measurement';
import { reasonLabel } from '@/lib/results-display';
import { type ClosureEndpoint, formatClosureRatio } from '../lib/closure-result';

echarts.use([LineChart, GridComponent, MarkLineComponent, TooltipComponent, CanvasRenderer]);

export function ClosureThroughRunChart({
  endpoints,
  unit,
  refusalInputLabel,
}: {
  endpoints: ClosureEndpoint[];
  unit: string;
  refusalInputLabel: (
    refusal: Extract<ClosureEndpoint['totals'], { reason: string }>
  ) => string | null | undefined;
}) {
  const theme = useChartTheme();
  const points = endpoints.map(({ end_hours, totals }): [number, number | null] => [
    end_hours,
    'closure' in totals ? totals.closure : null,
  ]);
  const labels = endpoints.map(({ totals }) => {
    if ('reason' in totals) {
      const input = refusalInputLabel(totals);
      return `${reasonLabel(totals.reason)}${input ? ` for ${input}` : ''}`;
    }
    return totals.closure_withheld ? 'Ratio withheld' : formatClosureRatio(totals.closure, unit);
  });
  return (
    <figure>
      <figcaption className="text-sm font-medium">
        Closure by shared time<span className="sr-only"> ({unit}), reference 1.0</span>
      </figcaption>
      <div aria-hidden="true">
        <EChart
          echarts={echarts}
          style={{ height: 160, width: '100%' }}
          option={{
            animation: CHART_ANIMATION,
            color: theme.series[0],
            grid: { left: 56, right: 34, top: 26, bottom: 30 },
            xAxis: {
              ...baseValueAxis(),
              axisLabel: {
                color: theme.foreground,
                formatter: (value: number) => `${formatTickValue(value)} h`,
              },
            },
            yAxis: {
              ...baseValueAxis(),
              name: unit,
              nameGap: 8,
              nameTextStyle: { color: theme.foreground },
              min: ({ min }: { min: number }) => (min >= 1 ? 0.95 : null),
              max: ({ max }: { max: number }) => (max <= 1 ? 1.05 : null),
              axisLabel: {
                color: theme.foreground,
                formatter: (value: number) => formatTickValue(value),
              },
              splitLine: { lineStyle: { color: theme.grid } },
            },
            tooltip: {
              trigger: 'axis',
              confine: true,
              extraCssText:
                'max-width: min(100%, 360px); white-space: normal; overflow-wrap: anywhere;',
              valueFormatter: (_value: unknown, dataIndex: number) => labels[dataIndex],
            },
            series: [
              {
                ...baseSeries(),
                name: 'Closure ratio',
                type: 'line',
                data: points,
                markLine: {
                  silent: true,
                  symbol: 'none',
                  lineStyle: { color: theme.foreground, type: 'dashed' },
                  label: { formatter: '1.0', color: theme.foreground },
                  data: [{ yAxis: 1 }],
                },
              },
            ],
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
