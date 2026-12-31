import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { curationAPI } from '@/lib/api/endpoints/curation';
import { dataSourcesAPI } from '@/lib/api/endpoints/data-sources';
import { formatMeasurement } from '@/lib/format-measurement';
import { runKeys } from '@/lib/run-query-keys';
import { formatUnitSymbol } from '@/lib/units';
import type { PointAddress } from '@/lib/validation/curation.schema';
import { useCurrentUser } from '@/providers/auth-provider';

async function fileName(run: string, source: string, signal: AbortSignal) {
  for (let offset = 0; ; offset += 100) {
    const page = await dataSourcesAPI.listForRun(run, { limit: 100, offset }, { signal });
    const file = page.data_sources.find(({ id }) => id === source);
    if (file) return file.filename ?? file.source_name;
    if (offset + page.limit >= page.total) return null;
  }
}

export function ReadingSource({
  run,
  cell,
  hours,
}: {
  run: string;
  cell: PointAddress;
  hours: number;
}) {
  const { scopeKey } = useCurrentUser();
  const [open, setOpen] = useState(false);
  const { data_source_id, row_index, column_name } = cell;
  const row = useQuery({
    queryKey: runKeys.curationRows(scopeKey, run, { data_source_id, row_index, hours }),
    enabled: open,
    queryFn: async ({ signal }) => {
      const [name, { measurements }] = await Promise.all([
        fileName(run, data_source_id, signal),
        curationAPI.listMetricMeasurements(run, { startHours: hours, endHours: hours }),
      ]);
      return {
        name,
        cells: measurements.filter(
          (m) => m.data_source_id === data_source_id && m.row_index === row_index
        ),
      };
    },
  });
  return (
    <div>
      <Button
        variant="link"
        size="sm"
        className="-ml-3 h-auto min-h-8 whitespace-normal text-left"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {open ? 'Hide source' : 'View source'} · row {row_index} · {column_name}
      </Button>
      {open && (
        <div className="space-y-1 rounded-md border p-3 text-xs">
          {row.isPending && <div role="status">Loading source row…</div>}
          {row.error && <LoadError error={row.error} onRetry={() => void row.refetch()} />}
          {row.data && (
            <>
              <h3 className="font-medium">
                {row.data.name} · row {row_index}
              </h3>
              {row.data.cells.some((item) => item.column_name === column_name) ? (
                <dl>
                  {row.data.cells.map((item) => (
                    <div
                      key={item.column_name}
                      className={`flex justify-between gap-3 py-1 ${item.column_name === column_name ? 'font-semibold text-primary' : ''}`}
                    >
                      <dt>{item.column_name}</dt>
                      <dd className="shrink-0 font-mono">
                        {formatMeasurement(item.value_numeric, formatUnitSymbol(item.unit))}
                      </dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <div role="alert">Reading unavailable. Refresh the run.</div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
