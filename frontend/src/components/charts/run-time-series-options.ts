import type { RunDataResponse } from '@/lib/validation/runs.schema';

export interface RunTimeSeriesSeries {
  name: string;
  type: 'line';
  data: [number, number | null][];
  smooth: boolean;
  showSymbol: boolean;
  itemStyle: { color: string };
  emphasis: { focus: 'series' };
  connectNulls: boolean;
}

export function hasRunTimeSeriesPoints(data: RunDataResponse): boolean {
  return data.variables.some((variable) => variable.times.length > 0);
}

export function buildRunTimeSeriesSeries(
  data: RunDataResponse,
  colors: string[]
): RunTimeSeriesSeries[] {
  return data.variables.map((variable, i) => ({
    name: variable.unit
      ? `${variable.variable_display_name} (${variable.unit})`
      : variable.variable_display_name,
    type: 'line' as const,
    data: variable.times.map((time, idx) => [time, variable.values[idx]]),
    smooth: true,
    showSymbol: false,
    itemStyle: { color: colors[i % colors.length] },
    emphasis: { focus: 'series' as const },
    connectNulls: false,
  }));
}
