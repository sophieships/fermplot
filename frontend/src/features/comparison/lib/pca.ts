import type { EChartsOption } from 'echarts';
import type { PcaResponse } from '@/lib/api/endpoints/runs';
import { baseValueAxis, CHART_ANIMATION } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import { formatMeasurementValue, formatTickValue } from '@/lib/format-measurement';
import { sanitizeCsvCell } from '@/lib/run-export';
import { formatMetricLabel, formatUnitSymbol } from '@/lib/units';
import { withProvenance } from './compare-export';

export type Fit = NonNullable<PcaResponse['fit']>;

export function variableLabel(data: PcaResponse, key: string) {
  const option = data.options[key];
  return option ? formatMetricLabel(option.label, formatUnitSymbol(option.unit)) : key;
}

export function componentLabel(fit: Fit, index: number) {
  return `PC${index + 1} (${formatMeasurementValue(fit.explained[index] * 100)}%)`;
}

const symbols = ['circle', 'rect', 'triangle', 'diamond', 'roundRect', 'pin'];

export function pcaOption(
  fit: Fit,
  data: PcaResponse,
  theme: ChartTheme,
  kind: 'scores' | 'loadings',
  color = '',
  selected = ''
): EChartsOption {
  const scores = kind === 'scores';
  const points = fit[kind];
  const keys = scores ? fit.run_ids : fit.variables;
  const levels = data.options[color]?.levels;
  const groups = [...new Set(fit.run_ids.map((id) => levels?.[id]))];
  // Equal axis scales preserve distances and loading directions.
  const bound = Math.max(...points.flat().map(Math.abs)) * 1.18;
  const axis = (index: number) => ({
    ...baseValueAxis(),
    name: componentLabel(fit, index),
    nameLocation: 'middle' as const,
    nameGap: index ? 44 : 28,
    nameTextStyle: { color: theme.foreground },
    min: -bound,
    max: bound,
    splitNumber: 4,
    splitLine: { lineStyle: { color: theme.grid } },
    axisLine: { show: true, lineStyle: { color: theme.axis } },
    axisLabel: {
      color: theme.mutedForeground,
      formatter: (value: number) => formatTickValue(value, bound / 4),
      showMinLabel: false,
      showMaxLabel: false,
    },
  });
  return {
    animation: CHART_ANIMATION,
    grid: { left: 58, right: 58, top: 58, bottom: 58 },
    textStyle: { fontFamily: theme.sans },
    xAxis: axis(0),
    yAxis: axis(1),
    tooltip: {
      trigger: 'item',
      confine: true,
      valueFormatter: (_, index) =>
        points[index].map((v, i) => `PC${i + 1} ${formatMeasurementValue(v)}`).join(' · '),
    },
    series: [
      {
        type: 'scatter',
        cursor: scores ? 'pointer' : 'default',
        label: {
          show: true,
          position: 'top',
          color: theme.foreground,
          fontSize: 11,
          width: 108,
          overflow: 'truncate',
          formatter: ({ dataIndex }) =>
            scores
              ? data.runs[keys[dataIndex]]
              : `${dataIndex + 1} · ${data.options[keys[dataIndex]].label}`,
        },
        labelLayout: { hideOverlap: true },
        data: points.map((value, i) => {
          const key = keys[i];
          const level = levels?.[key];
          const position = (['top', 'bottom'] as const).find(
            (side) =>
              !points.some(([x, y], j) => {
                const dy = (y - value[1]) * (side === 'top' ? 1 : -1);
                return (
                  i !== j && dy > 0 && dy < bound * 0.17 && Math.abs(x - value[0]) < bound * 0.34
                );
              })
          );
          const slot = scores && levels ? groups.indexOf(level) : 0;
          return {
            name: scores
              ? data.runs[key] + (levels ? ` · ${level ?? 'Missing'}` : '')
              : variableLabel(data, key),
            value,
            label: { show: !!position, position },
            symbol: scores ? symbols[Math.floor(slot / theme.series.length)] : 'diamond',
            symbolSize: scores && key === selected ? 16 : 10,
            itemStyle: {
              color: theme.series[slot % theme.series.length],
              borderWidth: scores && key === selected ? 2 : 0,
              borderColor: theme.foreground,
            },
          };
        }),
      },
    ],
  };
}

export function pcaCsv(data: PcaResponse, fit: Fit, color: string) {
  const { request, calculation_version, catalog_fingerprint, input_revisions, fingerprint, gaps } =
    data;
  const provenance = {
    request,
    calculation_version,
    catalog_fingerprint,
    input_revisions,
    fingerprint,
    gaps,
    color_by: color || null,
    explained: fit.explained,
  };
  const rows = [
    [
      'run_id',
      'run',
      'PC1',
      'PC2',
      color ? variableLabel(data, color) : 'condition',
      'variable_id',
      'variable',
      'unit',
      'value',
      'mean',
      'scale',
      'projected_difference',
      'distance_squared_contribution',
      'loading_PC1',
      'loading_PC2',
      'distance_outside_PC1_PC2',
    ],
    ...fit.run_ids.flatMap((id, i) =>
      fit.variables.map((key, j) => [
        id,
        data.runs[id],
        ...fit.scores[i],
        data.options[color]?.levels?.[id] ?? '',
        key,
        data.options[key].label,
        data.options[key].unit ?? '',
        fit.values[i][j],
        fit.means[j],
        fit.scales[j],
        fit.projected_differences[i][j],
        fit.distance_terms[i][j],
        ...fit.loadings[j],
        fit.residual_distances[i],
      ])
    ),
  ];
  const content = rows
    .map((row) => row.map((cell) => sanitizeCsvCell(String(cell))).join(','))
    .join('\n');
  return withProvenance(content, provenance);
}
