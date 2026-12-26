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
import { comparisonFormatter, formatTickValue } from '@/lib/format-measurement';
import { compareLevelOrder, decimalKey, type LevelOrder } from '@/lib/level-order';
import type { NiceAxisExtent } from '@/lib/numeric-extent';
import { blockLabel, SAMPLE_ROLE_LABELS } from '@/lib/results-display';
import { coincidentPointOffset, plotExtent } from './factor-plot';
import { type FactorUnitLabels, factorUnitLabel } from './factor-unit-label';
import { rangeComparisons } from './printed-comparisons';

const SYMBOLS = ['circle', 'rect', 'triangle', 'diamond', 'roundRect', 'pin'] as const;
const MISSING = 'missing';

function versionKey(condition: SummaryPlotCondition): string {
  return JSON.stringify([condition.factor_version_id, condition.unit_id, condition.dimensionless]);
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

export function levelOrder(condition: SummaryPlotCondition): LevelOrder {
  return condition.value_numeric === null
    ? (condition.value_categorical ?? '')
    : Number(condition.value_numeric);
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

export interface SummaryPlotLevel {
  key: string;
  label: string;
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
  unitLabel: string | undefined;
  block: string | null;
  numeric: boolean;
  missing: boolean;
  categories: string[];
  xExtent: NiceAxisExtent | null;
  points: SummaryPlotDatum[];
  means: FactorValueSummary[];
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
  const { objective, range_low, range_high } = response.response;
  const bounds =
    objective === 'within_range'
      ? [
          { side: 'Lower', declared: range_low },
          { side: 'Upper', declared: range_high },
        ]
      : [];
  const yExtent = plotExtent([
    ...points.map((point) => point.value),
    ...bounds.map((bound) => Number(bound.declared)),
  ]);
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
            offset: coincidentPointOffset(ids.indexOf(point.run_id), ids.length),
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
    format: comparisonFormatter(rangeComparisons(response)),
    missingSecondary: options.second_factor_id
      ? points.filter((point) => !point.secondary).length
      : 0,
  };
}

export type SummaryPlotModel = ReturnType<typeof summaryPlotModel>;

export function pointDescription(
  datum: SummaryPlotDatum,
  response: ResponseSummary,
  options: SummaryOptions,
  { units, format }: Pick<SummaryPlotModel, 'units' | 'format'>
): string[] {
  const { run, point } = datum;
  const source = options.condition_kind ?? 'planned';
  return [
    run.name,
    `${response.response.label}: ${format(point.value, response.output_unit?.symbol ?? response.balance_unit)} (exact ${point.value})`,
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
  model: SummaryPlotModel,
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
          return pointDescription(datum, response, options, model).map(escapeHtml).join('<br/>');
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
            `${model.format(group.statistics.mean, response.output_unit?.symbol ?? response.balance_unit)} · ${countLabel(group.statistics.run_count, 'run')}`,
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
        data: model.bounds.map(({ side, declared }) => ({
          yAxis: Number(declared),
          name: [`${side} limit`, declared, response.output_unit?.symbol ?? response.balance_unit]
            .filter(Boolean)
            .join(' '),
        })),
      },
    },
  ];
  const axisStroke = { lineStyle: { color: theme.axis } };
  const valueLabel = { color: theme.axis, formatter: (value: number) => formatTickValue(value) };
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
          axisLabel: valueLabel,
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
      axisLabel: valueLabel,
      axisLine: axisStroke,
      axisTick: axisStroke,
      splitLine: { lineStyle: { color: theme.grid } },
    },
    series,
  };
}
