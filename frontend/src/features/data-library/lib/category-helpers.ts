import type { MeasurementCategory, MetricListItem } from '@/lib/api/endpoints/metrics';

export const CATEGORY_LABELS: Record<MeasurementCategory, string> = {
  process_variable: 'Process variables',
  offline_assay: 'Offline assays',
  calculated: 'Calculated',
  derived: 'Derived',
};

export const CATEGORY_ORDER: MeasurementCategory[] = [
  'process_variable',
  'offline_assay',
  'calculated',
  'derived',
];

export function isMeasurementCategory(value: string | null): value is MeasurementCategory {
  return value !== null && Object.hasOwn(CATEGORY_LABELS, value);
}

export type MetricGroup = {
  category: MeasurementCategory | 'uncategorized';
  label: string;
  metrics: MetricListItem[];
};

export function groupMetricsByCategory(
  metrics: MetricListItem[]
): Map<MeasurementCategory | 'uncategorized', MetricListItem[]> {
  const grouped = new Map<MeasurementCategory | 'uncategorized', MetricListItem[]>();

  for (const metric of metrics) {
    const category = isMeasurementCategory(metric.measurement_category)
      ? metric.measurement_category
      : 'uncategorized';
    const existing = grouped.get(category);
    if (existing) {
      existing.push(metric);
    } else {
      grouped.set(category, [metric]);
    }
  }

  return grouped;
}

export function getSortedMetricGroups(
  groupedMetrics: Map<MeasurementCategory | 'uncategorized', MetricListItem[]>
): MetricGroup[] {
  const groups: MetricGroup[] = [];

  for (const category of CATEGORY_ORDER) {
    const metrics = groupedMetrics.get(category);
    if (metrics && metrics.length > 0) {
      groups.push({ category, label: CATEGORY_LABELS[category], metrics });
    }
  }

  const uncategorized = groupedMetrics.get('uncategorized');
  if (uncategorized && uncategorized.length > 0) {
    groups.push({ category: 'uncategorized', label: 'Uncategorized', metrics: uncategorized });
  }

  return groups;
}
