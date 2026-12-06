import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { GAS_METRICS, gasCurve, gasSeriesQuery } from '@/features/runs';
import { getApiErrorMessage } from '@/lib/error-utils';
import { numericExtent } from '@/lib/numeric-extent';
import { humanizeCode } from '@/lib/status';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { type CohortPlot, cohortXDomain } from '../lib/compare-cohort';
import type { CohortRun } from './cohort-strip';
import { CompareOverlay } from './compare-overlay';
import { CompareSkeleton } from './compare-states';
import { ComparisonMissingSeries } from './comparison-empty-result';

const GAS_READ_CONCURRENCY = 4;

export function CompareGasSeries({
  runIds,
  revisions,
  cohort,
  metric,
  slotColor,
  highlightRunId,
}: {
  runIds: readonly string[];
  revisions: ReadonlyMap<string, { data_revision: DataRevision }>;
  cohort: readonly CohortRun[];
  metric: string;
  slotColor: (slot: number) => string;
  highlightRunId: string | null;
}) {
  const { scopeKey } = useCurrentUser();
  const keys = runIds.map((id) => [id, revisions.get(id)?.data_revision] as const);
  const query = useQuery({
    queryKey: ['compare-gas-series', scopeKey, keys],
    staleTime: 0,
    queryFn: async ({ client, signal }) => {
      const reads = keys.map(([id, revision]) => gasSeriesQuery(scopeKey, id, revision));
      const batches = [];
      for (let offset = 0; offset < reads.length; offset += GAS_READ_CONCURRENCY) {
        signal.throwIfAborted();
        batches.push(
          await Promise.allSettled(
            reads
              .slice(offset, offset + GAS_READ_CONCURRENCY)
              .map((read) => client.fetchQuery(read))
          )
        );
      }
      return batches.flat();
    },
  });
  const { panels, causes, xDomain } = useMemo(() => {
    const byUnit = new Map<string | null, CohortPlot['series'][number][]>();
    const causes = [];
    for (const [index, result] of (query.data ?? []).entries()) {
      const runId = runIds[index];
      const { name: runName, slot, dash, condition } = cohort[index];
      const read = result.status === 'fulfilled' ? result.value : null;
      const series = read?.data?.series.find(
        (entry) => entry.origin === 'derived' && entry.metric === metric
      );
      const curve = series && gasCurve(series);
      if (!series || !curve?.points.some(([, value]) => value !== null)) {
        causes.push({
          runId,
          runName,
          code: read?.refusal?.code ?? 'no_series',
          label: 'No series',
          message:
            result.status === 'rejected'
              ? getApiErrorMessage(result.reason)
              : (read?.refusal?.message ?? 'No plottable values for this off-gas series.'),
          hint: null,
        });
        continue;
      }
      const unit = series.unit;
      const points = curve.points;
      const samples = points.map(([hours, value], i) => {
        const reason = series.points[i].reason;
        return { hours, value, pointNote: reason ? humanizeCode(reason) : undefined };
      });
      const entry = {
        ...curve,
        samples,
        seriesId: runId,
        seriesName: runName,
        runId,
        slot,
        dash,
        condition,
        assayPoints: [],
      };
      const entries = byUnit.get(unit) ?? [];
      entries.push(entry);
      byUnit.set(unit, entries);
    }
    const panels: CohortPlot[] = [...byUnit].map(([unit, series]) => ({
      code: JSON.stringify([metric, unit]),
      name: `${GAS_METRICS[metric]} · Derived`,
      unit,
      coordinateKey: 'run-elapsed',
      coordinateLabel: 'Elapsed time',
      canUseRunAnnotations: false,
      offline: false,
      series,
      yDomain: numericExtent(
        series.flatMap((entry) =>
          entry.points.flatMap(([, value]) => (value === null ? [] : [value]))
        )
      ),
    }));
    return { panels, causes, xDomain: cohortXDomain(panels) };
  }, [metric, query.data, runIds, cohort]);

  return (
    <section aria-labelledby="compare-gas-heading" className="mt-4 space-y-2">
      <h2 id="compare-gas-heading" className="text-sm font-medium">
        Off-gas rates · Elapsed time
      </h2>
      {query.isPending && <CompareSkeleton panelCount={1} />}
      {xDomain && (
        <CompareOverlay
          key={metric}
          panels={panels}
          cohortRunCount={runIds.length}
          xDomain={xDomain}
          xMode="relative"
          clockOriginMs={null}
          eventBands={[]}
          slotColor={slotColor}
          highlightRunId={highlightRunId}
        />
      )}
      <ComparisonMissingSeries causes={causes} />
    </section>
  );
}
