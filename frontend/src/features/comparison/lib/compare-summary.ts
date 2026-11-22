import type { RunComparisonResponse } from '@/lib/validation/runs.schema';
import type { SeriesDescriptor } from '@/lib/validation/series.schema';
import { numericExtent } from '@/lib/numeric-extent';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';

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

export interface CompareSample {
  hours: number;
  /** The reading's own `times` entry: clock-mode `hours` count from the epoch, so `last` and `at t` use this. */
  timeHours: number;
  value: number | null;
  quality: Quality;
}

function isSummaryReading(sample: CompareSample): sample is CompareSample & { value: number } {
  return sample.quality !== 'bad' && sample.value !== null && Number.isFinite(sample.value);
}

/** The `last:v1` final reading: good or suspect readings with a value, at the latest such time. */
function finalReading(samples: readonly CompareSample[]): { value: number | null; count: number } {
  let final: CompareSample | null = null;
  let count = 0;
  for (const sample of samples) {
    if (!isSummaryReading(sample)) continue;
    if (final === null || sample.timeHours > final.timeHours) {
      final = sample;
      count = 1;
    } else if (sample.timeHours === final.timeHours) count += 1;
  }
  return { value: count === 1 && final ? final.value : null, count };
}

/** The `event_value:v1` nearest reading: good or suspect readings with a value, at the least distance from `at` hours. */
function nearestReading(
  samples: readonly CompareSample[],
  at: number
): { value: number | null; count: number } {
  let nearest: CompareSample | null = null;
  let bestDistance = Number.POSITIVE_INFINITY;
  let count = 0;
  for (const sample of samples) {
    if (!isSummaryReading(sample)) continue;
    const distance = Math.abs(sample.timeHours - at);
    if (distance < bestDistance) {
      nearest = sample;
      bestDistance = distance;
      count = 1;
    } else if (distance === bestDistance) count += 1;
  }
  return { value: count === 1 && nearest ? nearest.value : null, count };
}

/** How many readings tie for the column's one reading; more than one means the column has no value. */
export function columnTieCount(samples: readonly CompareSample[], column: CompareColumn): number {
  if (column.aggregation === 'last') return finalReading(samples).count;
  if (column.aggregation === 'at_t') return nearestReading(samples, column.atHours ?? 0).count;
  return 1;
}

/** The aggregation's value, or null. Bad readings and nulls are skipped, not counted; `at t` takes the nearest sample and never interpolates. */
export function aggregateSamples(
  samples: readonly CompareSample[],
  column: CompareColumn
): number | null {
  const values: number[] = [];
  for (const sample of samples) {
    if (isSummaryReading(sample)) values.push(sample.value);
  }
  if (values.length === 0) return null;

  switch (column.aggregation) {
    case 'last':
      return finalReading(samples).value;
    case 'max':
    case 'min': {
      // Not `Math.max(...values)`: a long series exceeds the engine's argument cap and throws.
      const extent = numericExtent(values);
      if (!extent) return null;
      return column.aggregation === 'max' ? extent[1] : extent[0];
    }
    case 'mean':
      return values.reduce((total, value) => total + value, 0) / values.length;
    case 'at_t':
      return nearestReading(samples, column.atHours ?? 0).value;
  }
}

export function columnHeaderText(
  metricName: string,
  unit: string | null,
  column: CompareColumn
): string {
  const symbol = formatUnitSymbol(unit);
  const suffix = symbol ? ` (${symbol})` : '';
  if (column.aggregation === 'at_t') {
    return `${metricName} at ${Math.round(column.atHours ?? 0)} h${suffix}`;
  }
  const label = AGGREGATION_LABEL[column.aggregation];
  return `${label[0].toUpperCase()}${label.slice(1)} ${metricName}${suffix}`;
}

export function columnKey(column: CompareColumn): string {
  return column.aggregation === 'at_t'
    ? `${column.metricCode}:at_t:${Math.round(column.atHours ?? 0)}`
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
  for (const series of comparison.series)
    add(series.run_id, series.variable_name, series.descriptor);
  for (const excluded of comparison.quality_exclusions)
    add(excluded.run_id, excluded.variable_name, excluded.descriptor);
  for (const missing of comparison.missing_series)
    if (missing.descriptor) add(missing.run_id, missing.variable_name, missing.descriptor);
  return new Map([...identities].map(([key, values]) => [key, values.size]));
}
