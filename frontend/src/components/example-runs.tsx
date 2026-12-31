import { LineChart } from 'echarts/charts';
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { useState } from 'react';
import { EChart } from '@/components/charts/echart';
import { Button } from '@/components/ui/button';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { baseSeries, baseValueAxis, CHART_ANIMATION } from '@/lib/chart-rules';
import { useChartTheme } from '@/lib/chart-theme';
import { formatMeasurement, formatTickValue } from '@/lib/format-measurement';

echarts.use([LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer]);

const HOURS = [0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24];
const RUNS = ['A · 350 rpm', 'B · 550 rpm'];
const METRICS = [
  {
    name: 'Dissolved oxygen',
    unit: '%',
    values: [
      [98, 92, 77, 54, 27, 11, 6, 5, 9, 13, 31, 60, 84],
      [99, 95, 86, 73, 57, 41, 33, 30, 39, 62, 84, 92, 97],
    ],
  },
  {
    name: 'Glucose',
    unit: 'g/L',
    values: [
      [20, 19.5, 18.4, 17.1, 15.4, 13.6, 11.7, 9.3, 6.5, 3.4, 1.3, 0.3, 0.1],
      [20, 19.4, 18.2, 16.5, 14.1, 11.3, 8.1, 5.2, 2.4, 0.6, 0.1, 0, 0],
    ],
  },
];
export default function ExampleRuns() {
  const theme = useChartTheme();
  const [metric, setMetric] = useState(METRICS[0]);
  const axis = {
    ...baseValueAxis(),
    axisLabel: { color: theme.foreground, formatter: (value: number) => formatTickValue(value) },
    splitLine: { lineStyle: { color: theme.grid } },
  };
  return (
    <div className="min-w-0 space-y-3">
      <div className="flex flex-wrap gap-2">
        {METRICS.map((item) => (
          <Button
            key={item.name}
            size="sm"
            variant={item === metric ? 'default' : 'outline'}
            aria-pressed={item === metric}
            onClick={() => setMetric(item)}
          >
            {item.name} ({item.unit})
          </Button>
        ))}
      </div>
      <div aria-hidden="true">
        <EChart
          echarts={echarts}
          style={{ height: 230, width: '100%' }}
          option={{
            animation: CHART_ANIMATION,
            color: theme.series,
            grid: { left: 42, right: 24, top: 42, bottom: 44 },
            legend: { top: 0, textStyle: { color: theme.foreground }, selectedMode: false },
            xAxis: {
              ...axis,
              name: 'Elapsed time (h)',
              nameLocation: 'middle',
              nameGap: 28,
              nameTextStyle: { color: theme.foreground },
            },
            yAxis: axis,
            tooltip: {
              trigger: 'axis',
              confine: true,
            },
            series: RUNS.map((name, index) => ({
              ...baseSeries(),
              name,
              type: 'line',
              symbol: index === 0 ? 'circle' : 'diamond',
              symbolSize: 6,
              lineStyle: { type: index === 0 ? 'solid' : 'dashed' },
              tooltip: {
                valueFormatter: (_value: unknown, i: number) =>
                  formatMeasurement(metric.values[index][i], metric.unit),
              },
              data: HOURS.map((hour, i) => [hour, metric.values[index][i]]),
            })),
          }}
        />
      </div>
      <details>
        <summary className="cursor-pointer text-sm font-medium">
          Readings · {metric.name} ({metric.unit})
        </summary>
        <Table aria-label={metric.name}>
          <TableHeader>
            <TableRow>
              <TableHead>Time (h)</TableHead>
              {RUNS.map((name) => (
                <TableHead key={name}>{name}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {HOURS.map((hour, i) => (
              <TableRow key={hour}>
                <TableCell>{hour}</TableCell>
                {RUNS.map((name, index) => (
                  <TableCell key={name}>
                    {formatMeasurement(metric.values[index][i], metric.unit)}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </details>
    </div>
  );
}
