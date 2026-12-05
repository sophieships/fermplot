import type { EChartsOption, ScatterSeriesOption } from 'echarts';
import type {
  FactorValueSummary,
  ResponseSummary,
  SummaryOptions,
  SummaryPlotCondition,
  SummaryPlotPoint,
  SummaryRunContext,
} from '@/lib/api/endpoints/study-results';
import { baseValueAxis, CHART_ANIMATION } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import { countLabel } from '@/lib/count-label';
import { escapeHtml } from '@/lib/escape-html';
import { formatMeasurement, formatMeasurementValue } from '@/lib/format-measurement';
import { type NiceAxisExtent, niceExtent, numericExtent } from '@/lib/numeric-extent';
import { blockLabel, SAMPLE_ROLE_LABELS } from '@/lib/results-display';
import { type FactorUnitLabels, factorUnitLabel } from './factor-unit-label';

const SYMBOLS = ['circle', 'rect', 'triangle', 'diamond', 'roundRect', 'pin'] as const;
const MISSING = 'missing';

function versionKey(condition: SummaryPlotCondition): string {
  return JSON.stringify([condition.factor_version_id, condition.unit_id, condition.dimensionless]);
}

// Decimal strings retain authored precision; only equivalent spellings share a level.
function decimalKey(value: string): string {
  const [mantissa, exponent = '0'] = value.toLowerCase().split('e');
  const negative = mantissa.startsWith('-');
  const unsigned = mantissa.replace(/^[+-]/, '');
  const [integer, fraction = ''] = unsigned.split('.');
  let digits = `${integer}${fraction}`.replace(/^0+/, '');
  if (!digits) return '0';
  let power = Number(exponent) - fraction.length;
  while (digits.endsWith('0')) {
    digits = digits.slice(0, -1);
    power += 1;
  }
  return `${negative ? '-' : ''}${digits}e${power}`;
}

export function levelKey(condition: SummaryPlotCondition | null): string {
  return condition
    ? JSON.stringify([
        versionKey(condition),
        condition.value_numeric === null
          ? condition.value_categorical
          : decimalKey(condition.value_numeric),
      ])
    : MISSING;
}

export type LevelOrder = number | string;

export function levelOrder(condition: SummaryPlotCondition): LevelOrder {
  return condition.value_numeric === null
    ? (condition.value_categorical ?? '')
    : Number(condition.value_numeric);
}

export function compareLevelOrder(left: LevelOrder, right: LevelOrder): number {
  if (typeof left === 'number' && typeof right === 'number') return left - right;
  return String(left).localeCompare(String(right), undefined, { numeric: true });
}

function compareLevels(
  left: SummaryPlotCondition | null,
  right: SummaryPlotCondition | null
): number {
  if (!left || !right) return Number(!left) - Number(!right);
  return (
    versionKey(left).localeCompare(versionKey(right)) ||
    compareLevelOrder(levelOrder(left), levelOrder(right))
  );
}

export function conditionText(
  condition: SummaryPlotCondition | null,
  source: string,
  units: FactorUnitLabels = {}
): string {
  if (!condition) return `No ${source} value`;
  const unit = condition.value_numeric === null ? '' : factorUnitLabel(condition, units);
  return `${condition.factor_name}: ${condition.value_numeric ?? condition.value_categorical}${unit ? ` ${unit}` : ''}`;
}

export function conditionIdentity(condition: SummaryPlotCondition | null): string {
  return condition
    ? `Version ${condition.factor_version_id}${condition.unit_id ? ` · unit ${condition.unit_id}` : ''}`
    : '';
}

export interface SummaryPlotLevel {
  key: string;
  label: string;
  identity: string;
  color: string;
  symbol: (typeof SYMBOLS)[number];
}

export interface SummaryPlotDatum {
  point: SummaryPlotPoint;
  run: SummaryRunContext;
  x: number | string;
  offset: number;
  level: SummaryPlotLevel;
}

export interface SummaryPlotPanel {
  key: string;
  title: string;
  identity: string;
  unitLabel: string;
  block: string | null;
  numeric: boolean;
  missing: boolean;
  categories: string[];
  xExtent: NiceAxisExtent | null;
  points: SummaryPlotDatum[];
  means: FactorValueSummary[];
}

function plotExtent(values: number[]): NiceAxisExtent | null {
  const extent = numericExtent(values);
  if (!extent) return null;
  const [low, high] = extent;
  const pad = (high - low || Math.abs(low) || 1) * 0.08;
  return niceExtent([low - pad, high + pad]);
}

export function summaryPlotModel(
  response: ResponseSummary,
  runs: readonly SummaryRunContext[],
  options: SummaryOptions,
  theme: ChartTheme,
  units: FactorUnitLabels = {}
) {
  const points = response.plot?.points ?? [];
  const source = options.condition_kind ?? 'planned';
  const contexts = new Map(runs.map((run) => [run.id, run]));
  const conditions = new Map<string, SummaryPlotCondition | null>();
  for (const point of points) {
    const condition = options.second_factor_id ? point.secondary : null;
    conditions.set(options.second_factor_id ? levelKey(condition) : 'runs', condition);
  }
  const levels: SummaryPlotLevel[] = [...conditions.entries()]
    .sort(([, left], [, right]) => compareLevels(left, right))
    .map(([key, condition], index) => ({
      key,
      label: options.second_factor_id
        ? `${conditionText(condition, source, units)}${condition ? '' : ' for second factor'}`
        : 'Eligible run',
      identity: conditionIdentity(condition),
      color: key === MISSING ? theme.mutedForeground : theme.series[index % theme.series.length],
      symbol: SYMBOLS[index % SYMBOLS.length],
    }));
  const levelMap = new Map(levels.map((level) => [level.key, level]));
  const versions = new Map<string, SummaryPlotCondition>();
  for (const condition of [
    ...points.flatMap((point) => (point.primary ? [point.primary] : [])),
    ...(response.factor?.groups ?? []),
  ]) {
    versions.set(versionKey(condition), condition);
  }
  const bounds =
    response.response.objective === 'within_range'
      ? [Number(response.response.range_low), Number(response.response.range_high)]
      : [];
  const yExtent = plotExtent([...points.map((point) => point.value), ...bounds]);
  const panels: SummaryPlotPanel[] = [];
  const primaryName = versions.values().next().value?.factor_name ?? 'primary factor';
  const definitions: [string, SummaryPlotCondition | null][] = [...versions.entries()].sort(
    ([a], [b]) => a.localeCompare(b)
  );
  if (points.some((point) => point.primary === null)) definitions.push([MISSING, null]);
  for (const [key, condition] of definitions) {
    const versionPoints = points.filter((point) =>
      condition ? point.primary && versionKey(point.primary) === key : point.primary === null
    );
    const groups = (response.factor?.groups ?? []).filter((group) => versionKey(group) === key);
    const numeric = condition?.value_numeric != null;
    const categories = condition
      ? [
          ...new Set(
            versionPoints
              .map((point) => point.primary!.value_categorical!)
              .filter((value) => value !== null)
          ),
        ].sort()
      : [`No ${source} value`];
    const xExtent = numeric
      ? plotExtent(versionPoints.map((point) => Number(point.primary!.value_numeric)))
      : null;
    for (const block of response.blocks) {
      const blockPoints = versionPoints.filter(
        (point) => contexts.get(point.run_id)!.block_label === block.block_label
      );
      const overlaps = new Map<string, string[]>();
      for (const point of blockPoints) {
        const tie = JSON.stringify([levelKey(point.primary), point.value]);
        overlaps.set(tie, [...(overlaps.get(tie) ?? []), point.run_id]);
      }
      for (const ids of overlaps.values()) ids.sort();
      panels.push({
        key: JSON.stringify([key, block.block_label]),
        title: condition ? condition.factor_name : `No ${source} ${primaryName} value`,
        identity: conditionIdentity(condition),
        unitLabel: condition
          ? condition.value_numeric === null
            ? 'Categorical'
            : factorUnitLabel(condition, units)
          : 'Missing primary assignments',
        block: block.block_label,
        numeric,
        missing: !condition,
        categories,
        xExtent,
        points: blockPoints.map((point) => {
          const ids = overlaps.get(JSON.stringify([levelKey(point.primary), point.value]))!;
          return {
            point,
            run: contexts.get(point.run_id)!,
            x: point.primary
              ? point.primary.value_numeric !== null
                ? Number(point.primary.value_numeric)
                : point.primary.value_categorical!
              : categories[0],
            offset:
              (ids.indexOf(point.run_id) - (ids.length - 1) / 2) *
              Math.min(4, 40 / Math.max(1, ids.length - 1)),
            level: levelMap.get(options.second_factor_id ? levelKey(point.secondary) : 'runs')!,
          };
        }),
        means: groups.filter(
          (group) => group.block_label === block.block_label && group.statistics.mean !== null
        ),
      });
    }
  }
  return {
    panels,
    levels,
    yExtent,
    bounds,
    source,
    units,
    missingSecondary: options.second_factor_id
      ? points.filter((point) => !point.secondary).length
      : 0,
  };
}

export function pointDescription(
  datum: SummaryPlotDatum,
  response: ResponseSummary,
  options: SummaryOptions,
  units: FactorUnitLabels = {}
): string[] {
  const { run, point } = datum;
  const source = options.condition_kind ?? 'planned';
  return [
    run.name,
    `${response.response.label}: ${formatMeasurement(point.value, response.output_unit?.symbol)} (exact ${point.value})`,
    `${source}: ${conditionText(point.primary, source, units)}`,
    ...(options.second_factor_id
      ? [`${source}: ${conditionText(point.secondary, source, units)}`]
      : []),
    `${run.sample_role ? (Object.hasOwn(SAMPLE_ROLE_LABELS, run.sample_role) ? SAMPLE_ROLE_LABELS[run.sample_role] : 'Unknown role') : 'No planned unit'} · ${blockLabel(run.block_label)}`,
    ...(run.replicate_group
      ? [`Replicate ${run.replicate_group} · ${run.replicate_kind ?? 'unspecified'}`]
      : []),
  ];
}

export function summaryPlotOption(
  panel: SummaryPlotPanel,
  model: ReturnType<typeof summaryPlotModel>,
  response: ResponseSummary,
  options: SummaryOptions,
  theme: ChartTheme
): EChartsOption {
  const meanLabel = options.second_factor_id
    ? 'Level mean (all second-factor levels)'
    : 'Level mean';
  const series: ScatterSeriesOption[] = [
    {
      type: 'scatter',
      name: 'Eligible runs',
      symbolSize: 9,
      z: 3,
      data: panel.points.map((datum) => ({
        value: [datum.x, datum.point.value],
        symbolOffset: [datum.offset, 0],
        symbol: datum.level.symbol,
        itemStyle: {
          color: datum.level.color,
          borderColor: theme.card,
          borderWidth: 1,
          opacity: 1,
        },
      })),
      tooltip: {
        formatter: (params) => {
          const datum =
            panel.points[Array.isArray(params) ? params[0].dataIndex : params.dataIndex];
          return pointDescription(datum, response, options, model.units)
            .map(escapeHtml)
            .join('<br/>');
        },
      },
    },
    {
      type: 'scatter',
      name: meanLabel,
      symbol: 'rect',
      symbolSize: [18, 3],
      z: 4,
      itemStyle: { color: theme.foreground, opacity: 1 },
      data: panel.means.map((group) => [
        panel.numeric ? Number(group.value_numeric) : group.value_categorical!,
        group.statistics.mean!,
      ]),
      tooltip: {
        formatter: (params) => {
          const group = panel.means[Array.isArray(params) ? params[0].dataIndex : params.dataIndex];
          return [
            meanLabel,
            conditionText(group, model.source, model.units),
            `${formatMeasurement(group.statistics.mean, response.output_unit?.symbol)} · ${countLabel(group.statistics.run_count, 'run')}`,
            blockLabel(group.block_label),
          ]
            .map(escapeHtml)
            .join('<br/>');
        },
      },
      markLine: {
        silent: true,
        symbol: 'none',
        lineStyle: { color: theme.mutedForeground, type: 'dashed' },
        label: { position: 'insideEndTop', color: theme.mutedForeground, formatter: '{b}' },
        data: model.bounds.map((bound, index) => ({
          yAxis: bound,
          name: `${index ? 'Upper' : 'Lower'} limit ${formatMeasurement(bound, response.output_unit?.symbol)}`,
        })),
      },
    },
  ];
  const axisStroke = { lineStyle: { color: theme.axis } };
  return {
    animation: CHART_ANIMATION,
    grid: { left: 66, right: 32, top: 24, bottom: 48 },
    tooltip: {
      trigger: 'item',
      confine: true,
      backgroundColor: theme.card,
      borderColor: theme.border,
      textStyle: { color: theme.foreground },
      extraCssText: 'max-width: 360px; white-space: normal; overflow-wrap: anywhere;',
    },
    xAxis: panel.numeric
      ? {
          ...baseValueAxis(),
          ...panel.xExtent,
          axisLabel: { color: theme.axis, formatter: formatMeasurementValue },
          axisLine: axisStroke,
          axisTick: axisStroke,
          splitLine: { show: false },
        }
      : {
          type: 'category',
          data: panel.categories,
          axisLabel: { color: theme.axis, width: 90, overflow: 'truncate' },
          axisLine: axisStroke,
          axisTick: { ...axisStroke, show: true, alignWithLabel: true },
        },
    yAxis: {
      ...baseValueAxis(),
      ...model.yExtent,
      axisLabel: { color: theme.axis, formatter: formatMeasurementValue },
      axisLine: axisStroke,
      axisTick: axisStroke,
      splitLine: { lineStyle: { color: theme.grid } },
    },
    series,
  };
}
