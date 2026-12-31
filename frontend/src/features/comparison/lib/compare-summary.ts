import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { columnDecimals } from '@/lib/metric-columns';
import type { SeriesDescriptor } from '@/lib/series-identity';
import { formatUnitSymbol, metricNameWithoutUnit } from '@/lib/units';
import { comparisonPlotSeries } from './compare-assay-series';

export const COMPARE_AGGREGATIONS = ['last', 'max', 'min', 'mean', 'at_t'] as const;
export type CompareAggregation = (typeof COMPARE_AGGREGATIONS)[number];

export const AGGREGATION_LABEL: Record<CompareAggregation, string> = {
  last: 'final',
  max: 'max',
  min: 'min',
  mean: 'mean',
  at_t: 'at t',
};

export interface CompareColumn {
  metricCode: string;
  aggregation: CompareAggregation;
  atHours?: number;
}

export function columnHeaderText(
  metricName: string,
  unit: string | null,
  column: CompareColumn,
  anchorEvent: string | null = null
): string {
  const symbol = formatUnitSymbol(unit);
  const suffix = symbol ? ` (${symbol})` : '';
  if (column.aggregation === 'at_t') {
    const hours = column.atHours ?? 0;
    const time = anchorEvent
      ? `${Math.abs(hours)} h ${hours < 0 ? 'before' : 'after'} ${anchorEvent}`
      : `at ${hours} h`;
    return `${metricName} ${time}${suffix}`;
  }
  const label = AGGREGATION_LABEL[column.aggregation];
  return `${label[0].toUpperCase()}${label.slice(1)} ${metricName}${suffix}`;
}

export interface SummaryValue {
  value: number | null;
  unit?: string | null;
}

type UnitSymbols = ReadonlySet<string | null>;

export function plottedUnits(
  panels: readonly { metricCode: string; unit: string | null }[]
): ReadonlyMap<string, UnitSymbols> {
  const units = new Map<string, Set<string | null>>();
  for (const { metricCode, unit } of panels) {
    units.set(metricCode, (units.get(metricCode) ?? new Set()).add(formatUnitSymbol(unit)));
  }
  return units;
}

/**
 * How a column labels its values. When `mixed`, the header has no unit and each value carries
 * its own; a plotted unit counts even when its runs have no value here. `digits` holds the
 * shared decimals of each unit's values, so a 5000 mg/L run does not round 0.1234 g/L.
 */
export function summaryColumnFormat(
  metric: { name: string; unit: string | null },
  panelName: string | undefined,
  values: readonly SummaryValue[],
  plotted: UnitSymbols = new Set()
) {
  const byUnit = new Map<string | null, number[]>();
  for (const { value, unit } of values) {
    if (value === null) continue;
    const symbol = formatUnitSymbol(unit);
    byUnit.set(symbol, [...(byUnit.get(symbol) ?? []), value]);
  }
  const digits = new Map([...byUnit].map(([unit, numbers]) => [unit, columnDecimals(numbers)]));
  const units = [...new Set([...plotted, ...byUnit.keys()])];
  if (units.length > 1) {
    // A stored metric name can end in one run's unit, and a panel's name in its source.
    const name = units.reduce(metricNameWithoutUnit, metric.name);
    return { name, unit: null, mixed: true, digits };
  }
  const [unit = metric.unit] = units;
  return {
    name: panelName ?? metricNameWithoutUnit(metric.name, unit),
    unit,
    mixed: false,
    digits,
  };
}

export function columnKey(column: CompareColumn): string {
  return column.aggregation === 'at_t'
    ? `${column.metricCode}:at_t:${column.atHours ?? 0}`
    : `${column.metricCode}:${column.aggregation}`;
}

/** Columns from `?cols=`: `code:aggregation`, comma separated, `at_t` carrying its hour. Unparseable entries are dropped. */
export function parseCompareColumns(value: string | null): CompareColumn[] {
  if (!value) return [];
  const columns: CompareColumn[] = [];
  for (const entry of value.split(',')) {
    const [metricCode, aggregation, hours] = entry.split(':');
    if (!metricCode) continue;
    const known = COMPARE_AGGREGATIONS.find((candidate) => candidate === aggregation);
    if (!known) continue;
    const atHours = Number(hours);
    columns.push({
      metricCode,
      aggregation: known,
      ...(known === 'at_t' && Number.isFinite(atHours) ? { atHours } : {}),
    });
  }
  const seen = new Set<string>();
  return columns.filter((column) => {
    const key = columnKey(column);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function serializeCompareColumns(columns: readonly CompareColumn[]): string {
  return columns.map(columnKey).join(',');
}

export const DEFAULT_SUMMARY_COLUMNS = 3;

export function defaultSummaryColumns(metricCodes: readonly string[]): CompareColumn[] {
  return metricCodes.slice(0, DEFAULT_SUMMARY_COLUMNS).map((metricCode) => ({
    metricCode,
    aggregation: 'last' as const,
  }));
}

export function comparisonSeriesCounts(
  comparison: RunComparisonResponse
): ReadonlyMap<string, number> {
  const identities = new Map<string, Set<string>>();
  function add(runId: string, code: string, descriptor: SeriesDescriptor) {
    const key = JSON.stringify([runId, code]);
    const set = identities.get(key) ?? new Set<string>();
    set.add(
      JSON.stringify([
        descriptor.acquisition.id,
        descriptor.acquisition.source_kind,
        descriptor.acquisition.native_origin,
        descriptor.metric_id,
        descriptor.metric_version,
        descriptor.unit_id,
        descriptor.unit_symbol,
        descriptor.method,
        descriptor.basis,
        descriptor.catalog_fingerprint,
      ])
    );
    identities.set(key, set);
  }
  for (const series of comparisonPlotSeries(comparison))
    add(series.run_id, series.variable_name, series.descriptor);
  for (const excluded of comparison.quality_exclusions)
    add(excluded.run_id, excluded.variable_name, excluded.descriptor);
  for (const missing of comparison.missing_series)
    if (missing.descriptor) add(missing.run_id, missing.variable_name, missing.descriptor);
  return new Map([...identities].map(([key, values]) => [key, values.size]));
}

export interface SummaryCell extends SummaryValue {
  note: string | null;
  atTime?: AtTimeResult;
  source?: string;
  time?: string;
  mixedSource?: boolean;
  detail?: string;
}

export type ComparisonTimeResult = NonNullable<RunComparisonResponse['at_time_results']>[number];
export type AtTimeResult = Extract<ComparisonTimeResult, { run_id: string }>;

interface RankedRow {
  run: { id: string; name: string };
  cells: Record<string, SummaryCell>;
}

export function rankRuns(rows: RankedRow[], sort?: { id: string; desc: boolean }) {
  const ranks = new Map<string, string>();
  if (!sort || !rows[0]?.cells[sort.id]) return ranks;
  const groups = new Map<number, string[]>();
  const units = new Set<string | null>();
  for (const { run, cells } of rows) {
    const cell = cells[sort.id];
    if (cell.value === null) ranks.set(run.id, `Unranked · ${cell.note ?? 'Unavailable'}`);
    else {
      units.add(formatUnitSymbol(cell.unit));
      groups.set(cell.value, [...(groups.get(cell.value) ?? []), run.id]);
    }
  }
  if (units.size > 1) return new Map(rows.map((r) => [r.run.id, 'Unranked · mixed units']));
  let position = 1;
  for (const [, ids] of [...groups].sort(([x], [y]) => (sort.desc ? y - x : x - y))) {
    for (const id of ids)
      ranks.set(id, `Rank ${position}${ids.length > 1 ? ' · ' + ids.length + ' tied' : ''}`);
    position += ids.length;
  }
  return ranks;
}

export type MeetingSheet = {
  run_ids: string[];
  headers: string[];
  rows: (string | number | null)[][];
};

export function meetingSheet(
  rows: RankedRow[],
  columns: { key: string; header: string }[],
  ranking: Map<string, string>
): MeetingSheet {
  return {
    run_ids: rows.map((row) => row.run.id),
    headers: [
      'Run',
      ...(ranking.size ? ['Rank'] : []),
      ...columns.flatMap((c) => [c.header, 'Unit', 'Source', 'Time']),
    ],
    rows: rows.map((row) => [
      row.run.name,
      ...(ranking.size ? [ranking.get(row.run.id) ?? null] : []),
      ...columns.flatMap(({ key }) => {
        const c = row.cells[key];
        return [
          c.value ?? c.note ?? 'Unavailable',
          c.unit ?? null,
          (c.mixedSource ? 'Mixed sources · ' : '') +
            [c.source, c.detail].filter(Boolean).join(' · '),
          c.time ?? null,
        ];
      }),
    ]),
  };
}
