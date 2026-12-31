import { useQuery } from '@tanstack/react-query';
import { LoadError } from '@/components/load-error';
import { QuantityResult } from '@/components/quantity-result';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { type RunSummary, runsAPI } from '@/lib/api/endpoints/runs';
import { FRESHNESS_REASON_LABELS, jobFailureText } from '@/lib/results-display';
import { runKeys } from '@/lib/run-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';
import { CompareScale, type CompareScaleProps } from './compare-scale';

function DeclaredValues({ run, catalog }: { run: RunSummary; catalog: string }) {
  const { scopeKey } = useCurrentUser();
  const query = useQuery({
    queryKey: runKeys.quantities(scopeKey, run.id, run.data_revision, catalog),
    queryFn: ({ signal }) => runsAPI.quantities(run.id, { signal }),
    refetchOnMount: 'always',
    refetchOnWindowFocus: 'always',
    refetchInterval: (q) =>
      q.state.data?.some((row) => row.state === 'running' || row.state === 'queued') ? 2000 : false,
  });
  if (query.isError) return <LoadError error={query.error} onRetry={() => void query.refetch()} />;
  if (query.isPending) return <div role="status">Loading {run.name}…</div>;
  return (
    <section className="space-y-2 border-t py-3">
      <h3 className="text-sm font-semibold">{run.name}</h3>
      {!query.data.length && (
        <div className="text-sm text-muted-foreground">No quantities declared</div>
      )}
      {query.data.map(({ id, name, published, state, failure }) => (
        <div key={id} className="space-y-1 text-sm">
          <h4 className="font-medium">{name}</h4>
          {state !== 'succeeded' && <div>{failure ? jobFailureText(failure) : state}</div>}
          {published && (
            <>
              {!!published.stale_reasons.length && (
                <div>
                  Stale ·{' '}
                  {published.stale_reasons
                    .map((reason) => FRESHNESS_REASON_LABELS[reason])
                    .join(', ')}
                </div>
              )}
              <QuantityResult value={published.value} />
            </>
          )}
        </div>
      ))}
    </section>
  );
}

export function CompareQuantities({ runs, catalog, reload }: CompareScaleProps) {
  return (
    <>
      <Collapsible className="mt-3">
        <CollapsibleTrigger className="min-h-9 text-sm font-medium underline underline-offset-4">
          Declared run quantities
        </CollapsibleTrigger>
        <CollapsibleContent className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {runs.map((run) => (
            <DeclaredValues key={run.id} run={run} catalog={catalog} />
          ))}
        </CollapsibleContent>
      </Collapsible>
      <CompareScale runs={runs} catalog={catalog} reload={reload} />
    </>
  );
}
