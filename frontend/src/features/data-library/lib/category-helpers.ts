import type { MeasurementCategory, MetricListItem } from '@/lib/validation/metrics.schema';

export const CATEGORY_LABELS: Record<MeasurementCategory, string> = {
  process_variable: 'Process Variables',
  offline_assay: 'Offline Assays',
  calculated: 'Calculated',
  derived: 'Derived',
};

export const CATEGORY_ORDER: MeasurementCategory[] = [
  'process_variable',
  'offline_assay',
  'calculated',
  'derived',
];

export type MetricGroup = {
  category: MeasurementCategory | 'uncategorized';
  label: string;
  metrics: MetricListItem[];
};

export function groupMetricsByCategory(
  metrics: MetricListItem[]
): Map<MeasurementCategory | 'uncategorized', MetricListItem[]> {
  const grouped = new Map<MeasurementCategory | 'uncategorized', MetricListItem[]>();

  metrics.forEach((metric) => {
    const category = metric.measurement_category ?? 'uncategorized';
    const existing = grouped.get(category) ?? [];
    grouped.set(category, [...existing, metric]);
  });

  return grouped;
}

export function getSortedMetricGroups(
  groupedMetrics: Map<MeasurementCategory | 'uncategorized', MetricListItem[]>
): MetricGroup[] {
  const groups: MetricGroup[] = [];

  CATEGORY_ORDER.forEach((category) => {
    const metrics = groupedMetrics.get(category);
    if (metrics && metrics.length > 0) {
      groups.push({
        category,
        label: CATEGORY_LABELS[category],
        metrics,
      });
    }
  });

  const uncategorized = groupedMetrics.get('uncategorized');
  if (uncategorized && uncategorized.length > 0) {
    groups.push({
      category: 'uncategorized',
      label: 'Uncategorized',
      metrics: uncategorized,
    });
  }

  return groups;
}
