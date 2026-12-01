import type { MeasurementCategory } from '@/lib/api/endpoints/metrics';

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

export interface MetricGroup<Metric extends PlottableMetric = PlottableMetric> {
  label: string;
  metrics: Metric[];
}

export function groupMetricsByCategory<Metric extends PlottableMetric>(
  metrics: readonly Metric[]
): MetricGroup<Metric>[] {
  return CATEGORY_ORDER.map((category) => ({
    label: category === null ? UNCATEGORISED_LABEL : METRIC_CATEGORY_LABEL[category],
    metrics: metrics.filter((metric) => {
      const known =
        metric.category !== null && Object.hasOwn(METRIC_CATEGORY_LABEL, metric.category);
      return (known ? metric.category : null) === category;
    }),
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
