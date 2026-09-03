import { formatUnitSymbol } from '@/lib/units';
import type { MeasurementCategory } from '@/lib/validation/metrics.schema';

export interface PlottableMetric {
  code: string;
  name: string;
  unit: string | null;
  category: MeasurementCategory | null;
}

export const METRIC_CATEGORY_LABEL: Record<MeasurementCategory, string> = {
  process_variable: 'Process variables',
  offline_assay: 'Offline assays',
  calculated: 'Calculated',
  derived: 'Derived',
};

export const UNCATEGORISED_LABEL = 'Other';

const CATEGORY_ORDER: (MeasurementCategory | null)[] = [
  'process_variable',
  'offline_assay',
  'calculated',
  'derived',
  null,
];

export interface MetricGroup {
  label: string;
  metrics: PlottableMetric[];
}

export function groupMetricsByCategory(metrics: readonly PlottableMetric[]): MetricGroup[] {
  return CATEGORY_ORDER.map((category) => ({
    label: category === null ? UNCATEGORISED_LABEL : METRIC_CATEGORY_LABEL[category],
    metrics: metrics.filter((metric) => (metric.category ?? null) === category),
  })).filter((group) => group.metrics.length > 0);
}

export function filterMetrics(
  metrics: readonly PlottableMetric[],
  query: string
): PlottableMetric[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [...metrics];
  return metrics.filter(
    (metric) =>
      metric.name.toLowerCase().includes(needle) || metric.code.toLowerCase().includes(needle)
  );
}

// Only an exact trailing unit is dropped, compared after `formatUnitSymbol` so `(C)` and
// `°C` match; `Optical Density (600nm)` keeps its parenthesis.
export function metricNameWithoutUnit(name: string, unit: string | null): string {
  const symbol = formatUnitSymbol(unit);
  if (!symbol) return name;
  const trailing = /^(.*?)\s*\(([^()]*)\)\s*$/.exec(name);
  if (!trailing) return name;
  if (formatUnitSymbol(trailing[2]) !== symbol) return name;
  // A name that is only its unit strips to the empty string; the raw name at least identifies the curve.
  return trailing[1] || name;
}
