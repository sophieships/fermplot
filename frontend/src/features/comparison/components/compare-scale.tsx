import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { LoadError } from '@/components/load-error';
import { formatScaleMean, ScaleColumns, useVisibleScale } from '@/components/scale-columns';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { scaleQuery } from '@/lib/api/endpoints/run-scale';
import type { RunSummary } from '@/lib/api/endpoints/runs';
import { NO_VALUE } from '@/lib/format-measurement';
import { useCurrentUser } from '@/providers/auth-provider';

export type CompareScaleProps = {
  runs: RunSummary[];
  catalog: string;
  reload: () => void;
};

function ScaleRow({ run, catalog, reload }: Omit<CompareScaleProps, 'runs'> & { run: RunSummary }) {
  const { scopeKey } = useCurrentUser();
  const columns = useVisibleScale();
  const query = useQuery(scaleQuery(scopeKey, run.id, run.data_revision, catalog));
  const stale =
    query.data &&
    (query.data.data_revision !== run.data_revision || query.data.catalog_fingerprint !== catalog);
  const scale = query.isError || stale ? undefined : query.data;
  return (
    <>
      <tr className="border-t">
        <th scope="row" className="min-w-32 px-3 py-2 text-left">
          <Link
            className="underline underline-offset-4"
            to="/runs/$id"
            params={{ id: run.id }}
            search={{ tab: 'analysis' }}
          >
            {run.name}
          </Link>
          {scale?.vessel_name && (
            <div className="font-normal text-muted-foreground">{scale.vessel_name}</div>
          )}
        </th>
        {query.isError ? (
          <td colSpan={columns.length + 1}>
            <LoadError error={query.error} onRetry={() => void query.refetch()} />
          </td>
        ) : stale ? (
          <td className="px-3 text-left" colSpan={columns.length + 1}>
            Equipment data changed.{' '}
            <button type="button" className="min-h-6 underline" onClick={reload}>
              Refresh comparison
            </button>
          </td>
        ) : !scale?.window ? (
          <td className="px-3 text-left" colSpan={columns.length + 1}>
            {query.isPending ? 'Loading…' : 'No saved window'}
          </td>
        ) : (
          <>
            <td className="whitespace-nowrap px-3 py-2">
              {scale.window.start_hours}–{scale.window.end_hours}
            </td>
            {columns.map(({ metric }) => {
              const row = scale.means.find((m) => m.metric === metric);
              return (
                <td className="px-3 py-2" key={metric}>
                  {row ? (row.reason ?? formatScaleMean(row, false)) : NO_VALUE}
                  {row && row.skipped > 0 && (
                    <div className="text-xs text-muted-foreground">{row.skipped} skipped</div>
                  )}
                </td>
              );
            })}
          </>
        )}
      </tr>
      {scale?.window && (
        <tr>
          <td
            colSpan={columns.length + 2}
            className="px-3 pb-3 text-left text-xs text-muted-foreground"
          >
            {scale.warning && <div className="font-medium text-foreground">{scale.warning}</div>}
            {scale.assumptions.join(' · ')}
          </td>
        </tr>
      )}
    </>
  );
}

export function CompareScale({ runs, catalog, reload }: CompareScaleProps) {
  const columns = useVisibleScale();
  return (
    <Collapsible className="mt-2">
      <CollapsibleTrigger className="min-h-9 text-sm font-medium underline underline-offset-4">
        Equipment scale
      </CollapsibleTrigger>
      <CollapsibleContent className="space-y-2 rounded-lg border bg-card p-4">
        <h3 className="text-sm font-medium">Columns for Compare and Excel</h3>
        <ScaleColumns />
        {columns.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-right text-sm tabular-nums">
              <caption className="pb-2 text-left text-xs text-muted-foreground">
                Time-weighted means over each run’s saved window
              </caption>
              <thead>
                <tr>
                  <th scope="col" className="px-3 py-2 text-left">
                    Run
                  </th>
                  <th scope="col" className="px-3 py-2">
                    Window (h)
                  </th>
                  {columns.map(({ metric, label }) => (
                    <th className="px-3 py-2" scope="col" key={metric}>
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => (
                  <ScaleRow key={run.id} run={run} catalog={catalog} reload={reload} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}
