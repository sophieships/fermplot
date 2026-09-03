'use client';

import { useEffect, useRef, useState } from 'react';
import { useMetricsCatalog } from '@/features/runs/hooks/use-metrics-catalog';
import { metricNameWithoutUnit, type PlottableMetric } from '@/features/runs/lib/plottable-metrics';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';

// Only the metric list is needed, so the request asks for the smallest series the endpoint
// sends (`max_points_per_series` floor 10); unfiltered, a cohort change fetched a megabyte.

const CATALOG_POINTS_PER_SERIES = 10;

export interface CohortMetrics {
  metrics: PlottableMetric[];
  offlineCodes: ReadonlySet<string>;
  loading: boolean;
}

export function useCohortMetrics(runIds: readonly string[]): CohortMetrics {
  const catalog = useMetricsCatalog();
  const [metrics, setMetrics] = useState<PlottableMetric[]>([]);
  const [loading, setLoading] = useState(false);
  const controllerRef = useRef<AbortController | null>(null);
  const key = runIds.join(',');

  const categoryByCode = new Map(
    (catalog.data ?? []).map((metric) => [metric.code, metric.measurement_category ?? null])
  );

  useEffect(() => {
    controllerRef.current?.abort();
    const ids = key === '' ? [] : key.split(',');
    if (ids.length === 0) {
      setMetrics([]);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    controllerRef.current = controller;
    setLoading(true);

    void (async () => {
      try {
        const response = await runsAPI.compare(
          { run_ids: ids, max_points_per_series: CATALOG_POINTS_PER_SERIES },
          { signal: controller.signal }
        );
        if (controller.signal.aborted) return;
        setMetrics(
          response.metrics.map((metric) => ({
            code: metric.variable_name,
            name: metricNameWithoutUnit(metric.variable_display_name, metric.units[0] ?? null),
            unit: metric.units[0] ?? null,
            category: null,
          }))
        );
      } catch (error) {
        if (controller.signal.aborted) return;
        // Quiet: the chip bar falls back to the metrics the comparison itself returned.
        logError(error, { operation: 'fetchCohortMetrics' });
        setMetrics([]);
      } finally {
        if (controllerRef.current === controller) {
          controllerRef.current = null;
          if (!controller.signal.aborted) setLoading(false);
        }
      }
    })();

    return () => controller.abort();
  }, [key]);

  const enriched = metrics.map((metric) => ({
    ...metric,
    category: categoryByCode.get(metric.code) ?? null,
  }));

  return {
    metrics: enriched,
    offlineCodes: new Set(
      enriched.filter((metric) => metric.category === 'offline_assay').map((metric) => metric.code)
    ),
    loading,
  };
}
