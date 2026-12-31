import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { type RunComparisonResponse, runsAPI } from '@/lib/api/endpoints/runs';
import type { PlottableMetric } from '@/lib/plottable-metrics';
import { metricNameWithoutUnit } from '@/lib/units';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import type { PinnedSnapshotRef } from './use-comparison-data';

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

export function metricOption(metric: RunComparisonResponse['metrics'][number]): PlottableMetric {
  return {
    code: metric.variable_name,
    name: metricNameWithoutUnit(metric.variable_display_name, metric.units[0] ?? null),
    unit: metric.units[0] ?? null,
    category: metric.measurement_category ?? null,
  };
}

export function useCohortMetrics(
  runIds: readonly string[],
  enabled: boolean,
  pinnedSnapshotRef: PinnedSnapshotRef,
  requested: readonly string[]
): CohortMetrics {
  const { scopeKey } = useCurrentUser();
  const selection = JSON.stringify([scopeKey, runIds]);
  const [firstPage, setFirstPage] = useState<{
    selection: string;
    metrics: PlottableMetric[];
    signal: AbortSignal;
  }>();
  const query = useQuery({
    queryKey: ['cohort-metrics', scopeKey, runIds],
    queryFn: async ({ signal }) => {
      // Serial discovery leaves the second demo slot free for the plotted comparison.
      const responses: RunComparisonResponse[] = [];
      for (let offset = 0; offset < runIds.length; offset += MAX_COMPARISON_RUNS) {
        signal.throwIfAborted();
        responses.push(
          await runsAPI.compare(
            {
              run_ids: runIds.slice(offset, offset + MAX_COMPARISON_RUNS),
              max_points_per_series: CATALOG_POINTS_PER_SERIES,
              event_anchor_kind: null,
            },
            { signal }
          )
        );
        if (offset === 0 && runIds.length > MAX_COMPARISON_RUNS && !signal.aborted) {
          setFirstPage({ selection, metrics: responses[0].metrics.map(metricOption), signal });
        }
      }
      return responses;
    },
    enabled: enabled && runIds.length > 0,
    // A list that lost a plotted metric would disable the pinned comparison and clear it.
    refetchOnReconnect: () => !pinnedSnapshotRef.current,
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
  // Once every requested code is present, later pages cannot change the selection.
  // The plot still reads every run. Show-all and fallback selections need the full list.
  const earlyMetrics =
    query.isLoading &&
    firstPage?.selection === selection &&
    !firstPage.signal.aborted &&
    requested.length > 0 &&
    requested.every((code) => firstPage.metrics.some((metric) => metric.code === code))
      ? firstPage.metrics
      : [];
  const metrics = query.data?.metrics ?? earlyMetrics;

  return {
    metrics,
    events: query.data?.events ?? {},
    runs: query.data?.runs ?? [],
    loading: query.isLoading,
    error: query.error,
    reload: () => void query.refetch(),
  };
}
