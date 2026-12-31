import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { type RunComparisonResponse, runsAPI } from '@/lib/api/endpoints/runs';
import { MAX_PLOTTED_METRICS } from '@/lib/metric-presets';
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
    checked?: string;
  }>();
  const query = useQuery({
    queryKey: ['cohort-metrics', scopeKey, runIds],
    queryFn: async ({ signal, client, queryKey }) => {
      const discover = (ids: string[], metrics?: string[]) =>
        runsAPI.compare(
          {
            run_ids: ids,
            max_points_per_series: CATALOG_POINTS_PER_SERIES,
            event_anchor_kind: null,
            metrics,
          },
          { signal }
        );
      // Even ten plot points require reading the entire channel for its summary. Check
      // the selected metrics first on large cohorts that fit in one request.
      if (
        runIds.length >= MAX_COMPARISON_RUNS / 2 &&
        runIds.length <= MAX_COMPARISON_RUNS &&
        requested.length > 0 &&
        requested.length <= MAX_PLOTTED_METRICS &&
        requested.every((code) => /^\P{Cc}+$/u.test(code)) &&
        !client.getQueryData(queryKey)
      ) {
        const page = await discover([...runIds], [...requested]);
        signal.throwIfAborted();
        setFirstPage({
          selection,
          metrics: page.metrics.map(metricOption),
          signal,
          checked: JSON.stringify(requested),
        });
      }
      // Serial discovery leaves the second demo slot free for the plotted comparison.
      const responses: RunComparisonResponse[] = [];
      for (let offset = 0; offset < runIds.length; offset += MAX_COMPARISON_RUNS) {
        signal.throwIfAborted();
        responses.push(await discover(runIds.slice(offset, offset + MAX_COMPARISON_RUNS)));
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
  // Only a check across every run can establish that a requested code is absent.
  // The plot still reads every run. Show-all and fallback selections need the full list.
  const earlyMetrics =
    firstPage?.selection === selection &&
    !firstPage.signal.aborted &&
    requested.length > 0 &&
    (firstPage.checked
      ? firstPage.checked === JSON.stringify(requested)
      : requested.every((code) => firstPage.metrics.some((metric) => metric.code === code)))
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
