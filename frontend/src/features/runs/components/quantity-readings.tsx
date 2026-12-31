import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { type QuantityRead, runsAPI } from '@/lib/api/endpoints/runs';
import { balanceRoleLabel } from '@/lib/balance-role-labels';
import { runKeys } from '@/lib/run-query-keys';
import { humanizeCode } from '@/lib/status';
import { useCurrentUser } from '@/providers/auth-provider';
import { type Bounds, QuantityPlot, resolvedBounds } from './quantity-plot';

type Publication = NonNullable<QuantityRead['published']>;
export function QuantityReadings({ runId, published }: { runId: string; published: Publication }) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const { scopeKey } = useCurrentUser();
  const id = published.analysis_run_id;
  const query = useQuery({
    queryKey: runKeys.quantityReadings(scopeKey, runId, id, offset),
    queryFn: ({ signal }) => runsAPI.quantityReadings(runId, id, offset, { signal }),
    enabled: open,
  });
  const { value } = published;
  const readings = query.data?.readings ?? [];
  const plots = new Map<
    string,
    { name: string; unit: string | null; points: [number, number][]; bounds: Bounds }
  >();
  for (const row of readings) {
    const meta = 'inputs' in value ? value.inputs[row.role ?? ''] : value;
    if (
      !meta ||
      row.time_hours === null ||
      row.value === null ||
      row.censoring ||
      row.exclusion ||
      row.quality === 'bad' ||
      (row.quality === 'suspect' && !value.spec.selection.quality.includes('suspect'))
    )
      continue;
    const key = [row.role, row.unit].join('/');
    if (!plots.has(key)) {
      plots.set(key, {
        name: meta.metric,
        unit: row.unit,
        points: [],
        bounds: resolvedBounds(value, row.role),
      });
    }
    plots.get(key)?.points.push([row.time_hours, row.value]);
  }
  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger className="min-h-7 text-sm underline underline-offset-4">
        Plot and saved readings
      </CollapsibleTrigger>
      <CollapsibleContent className="space-y-3">
        {query.isError ? (
          <LoadError error={query.error} onRetry={() => void query.refetch()} />
        ) : query.isPending ? (
          <div role="status">Loading readings…</div>
        ) : (
          <>
            {[...plots].map(([key, series]) => (
              <QuantityPlot
                key={key}
                series={{ ...series, reading_count: series.points.length }}
                bounds={series.bounds}
              />
            ))}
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
      </CollapsibleContent>
    </Collapsible>
  );
}
