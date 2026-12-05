'use client';

import { useQuery } from '@tanstack/react-query';
import type { PlottableMetric } from '@/features/runs/lib/plottable-metrics';
import { type RunComparisonResponse, runsAPI } from '@/lib/api/endpoints/runs';
import { metricNameWithoutUnit } from '@/lib/units';
import { useCurrentUser } from '@/providers/auth-provider';

// Only the metric list is needed, so the request asks for the smallest series the endpoint
// sends (`max_points_per_series` floor 10); unfiltered, a cohort change fetched a megabyte.

const CATALOG_POINTS_PER_SERIES = 10;

export interface CohortMetrics {
  metrics: PlottableMetric[];
  assayMetrics: PlottableMetric[];
  offlineCodes: ReadonlySet<string>;
  events: RunComparisonResponse['events'];
  loading: boolean;
  error: Error | null;
  reload: () => void;
}

function metricOption(metric: RunComparisonResponse['metrics'][number]): PlottableMetric {
  return {
    code: metric.variable_name,
    name: metricNameWithoutUnit(metric.variable_display_name, metric.units[0] ?? null),
    unit: metric.units[0] ?? null,
    category: metric.measurement_category ?? null,
  };
}

export function useCohortMetrics(runIds: readonly string[]): CohortMetrics {
  const { scopeKey } = useCurrentUser();
  const query = useQuery({
    queryKey: ['cohort-metrics', scopeKey, runIds],
    queryFn: ({ signal }) =>
      runsAPI.compare(
        { run_ids: [...runIds], max_points_per_series: CATALOG_POINTS_PER_SERIES },
        { signal }
      ),
    enabled: runIds.length > 0,
    select: (response) => ({
      events: response.events,
      metrics: response.metrics.map(metricOption),
      assayMetrics: (response.assay_metrics ?? [])
        .filter(
          (assay) =>
            !response.metrics.some((metric) => metric.variable_name === assay.variable_name)
        )
        .map(metricOption),
    }),
  });
  const metrics = query.data?.metrics ?? [];

  return {
    metrics,
    events: query.data?.events ?? {},
    assayMetrics: query.data?.assayMetrics ?? [],
    offlineCodes: new Set(
      metrics.filter((metric) => metric.category === 'offline_assay').map((metric) => metric.code)
    ),
    loading: query.isLoading,
    error: query.error,
    reload: () => void query.refetch(),
  };
}
