import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import { quantityReviewAPI } from '@/lib/api/endpoints/quantity-review';
import { type QuantityRead } from '@/lib/api/endpoints/runs';
import { balanceRoleLabel } from '@/lib/balance-role-labels';
import { runKeys } from '@/lib/run-query-keys';
import { humanizeCode } from '@/lib/status';
import { useCurrentUser } from '@/providers/auth-provider';
import { QuantityPlot, resolvedBounds } from './quantity-plot';

type Publication = NonNullable<QuantityRead['published']>;
export default function QuantityReadings({
  runId,
  published,
}: {
  runId: string;
  published: Publication;
}) {
  const [offset, setOffset] = useState(0);
  const { scopeKey } = useCurrentUser();
  const id = published.analysis_run_id;
  const page = (start: number) => ({
    queryKey: runKeys.quantityReadings(scopeKey, runId, id, start),
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      quantityReviewAPI.quantityReadings(runId, id, start, { signal }),
    staleTime: Infinity,
  });
  const first = useQuery(page(0));
  const query = useQuery(page(offset));
  const { value } = published;
  const readings = query.data?.readings ?? [];
  if (first.isError) return <LoadError error={first.error} onRetry={() => void first.refetch()} />;
  return (
    <div className="space-y-3">
      {first.data?.plots.map((plot) => (
        <QuantityPlot
          key={[plot.role, plot.unit].join('/')}
          series={{
            ...plot,
            name:
              'inputs' in value
                ? (value.inputs[plot.role ?? '']?.metric ?? balanceRoleLabel(plot.role ?? ''))
                : value.metric,
          }}
          bounds={resolvedBounds(value, plot.role)}
        />
      ))}
      {query.isError ? (
        <LoadError error={query.error} onRetry={() => void query.refetch()} />
      ) : query.isPending ? (
        <div role="status">Loading readings…</div>
      ) : (
        <>
          <div className="max-h-72 overflow-auto">
            <table className="w-full text-left text-sm tabular-nums">
              <caption className="text-left">Saved inputs, including excluded readings</caption>
              <thead className="sticky top-0 bg-background">
                <tr>
                  <th>Input</th>
                  <th>Time (h)</th>
                  <th>Value</th>
                  <th>Quality</th>
                  <th>Exclusion</th>
                </tr>
              </thead>
              <tbody>
                {readings.map((r, i) => (
                  <tr key={offset + i} className="border-t">
                    <td>
                      {r.role ? balanceRoleLabel(r.role) : 'Series'} {r.sample}
                    </td>
                    <td>{r.time_hours ?? '—'}</td>
                    <td>
                      {r.censoring === 'left' ? '<' : r.censoring === 'right' ? '>' : ''}
                      {r.value ?? '—'} {r.unit}
                    </td>
                    <td>{r.quality}</td>
                    <td>{r.exclusion ? humanizeCode(r.exclusion) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <TablePagination
            label="Saved input pages"
            total={query.data.total}
            limit={200}
            offset={offset}
            onOffsetChange={setOffset}
          />
        </>
      )}
    </div>
  );
}
