import { useQuery } from '@tanstack/react-query';
import { type RunComparisonResponse, runsAPI } from '@/lib/api/endpoints/runs';
import type { PlottableMetric } from '@/lib/plottable-metrics';
import { metricNameWithoutUnit } from '@/lib/units';
import { type ComparisonGroup, MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';

// Only the metric list is needed, so the request asks for the smallest series the endpoint
// sends (`max_points_per_series` floor 10); unfiltered, a cohort change fetched a megabyte.

const CATALOG_POINTS_PER_SERIES = 10;

export interface CohortMetrics {
  metrics: PlottableMetric[];
  events: RunComparisonResponse['events'];
  runs: RunComparisonResponse['runs'];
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

export function useCohortMetrics(
  runIds: readonly string[],
  group: ComparisonGroup,
  enabled: boolean
): CohortMetrics {
  const { scopeKey } = useCurrentUser();
  const batchSize =
    group === 'treatment' ? Math.min(runIds.length, MAX_COMPARISON_RUNS) : runIds.length;
  const query = useQuery({
    queryKey: ['cohort-metrics', scopeKey, runIds, batchSize],
    queryFn: ({ signal }) => {
      // Small per-run reads discover metrics without aggregating unselected treatment readings.
      const requests = [];
      for (let offset = 0; offset < runIds.length; offset += batchSize) {
        requests.push(
          runsAPI.compare(
            {
              run_ids: runIds.slice(offset, offset + batchSize),
              max_points_per_series: CATALOG_POINTS_PER_SERIES,
              event_anchor_kind: null,
            },
            { signal }
          )
        );
      }
      return Promise.all(requests);
    },
    enabled: enabled && runIds.length > 0,
    select: (responses) => ({
      events: Object.assign({}, ...responses.map((response) => response.events)),
      runs: responses.flatMap((response) => response.runs),
      metrics: [
        ...new Map(
          responses.flatMap((response) =>
            response.metrics.map((metric) => [metric.variable_name, metricOption(metric)] as const)
          )
        ).values(),
      ],
    }),
  });
  const metrics = query.data?.metrics ?? [];

  return {
    metrics,
    events: query.data?.events ?? {},
    runs: query.data?.runs ?? [],
    loading: query.isLoading,
    error: query.error,
    reload: () => void query.refetch(),
  };
}
