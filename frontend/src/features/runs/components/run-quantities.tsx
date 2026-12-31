import { useQuery } from '@tanstack/react-query';
import { lazy, Suspense, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { QuantityResult } from '@/components/quantity-result';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Skeleton } from '@/components/ui/skeleton';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type QuantityCommand, type QuantityRead, runsAPI } from '@/lib/api/endpoints/runs';
import { formatTimestamp } from '@/lib/format-timestamp';
import { FRESHNESS_REASON_LABELS, jobFailureText } from '@/lib/results-display';
import { runKeys } from '@/lib/run-query-keys';
import { humanizeCode } from '@/lib/status';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { commandRefusal } from '../lib/run-write';

function GrowthWindowSource({ row }: { row: QuantityRead }) {
  const suggested = row.selection?.suggested;
  const actual = row.spec.selection.window;
  if (!suggested || actual.kind !== 'interval') return null;
  const accepted =
    suggested.start_hours === actual.start_hours && suggested.end_hours === actual.end_hours;
  return (
    <div className="text-xs text-muted-foreground">
      {accepted
        ? 'Suggested window accepted'
        : `Edited from the suggested window of ${suggested.start_hours} to ${suggested.end_hours} h`}
    </div>
  );
}

const QuantityRepair = lazy(() =>
  import('./quantity-repair').then((m) => ({ default: m.QuantityRepair }))
);
const QuantityReadings = lazy(() => import('./quantity-readings'));
const QuantityEditor = lazy(() =>
  import('./quantity-editor').then((m) => ({ default: m.QuantityEditor }))
);
const QuantityRemoval = lazy(() =>
  import('./quantity-form').then((m) => ({ default: m.QuantityRemoval }))
);

export function RunQuantities({
  canEdit,
  runId,
  dataRevision,
  catalogFingerprint,
}: {
  canEdit: boolean;
  runId: string;
  dataRevision: DataRevision;
  catalogFingerprint: string;
}) {
  const { scopeKey } = useCurrentUser();
  const [editor, setEditor] = useState<{
    action: 'declare' | 'remove' | 'edit';
    row?: QuantityRead;
    initialMethod?: 'event_value:v1' | 'last:v1';
  } | null>(null);
  const command = useReceiptCommand({
    invalidate: [runKeys.quantities(scopeKey, runId, dataRevision, catalogFingerprint)],
    refusal: commandRefusal('Saving run quantities requires the scientist role.'),
    onReceipt: () => setEditor(null),
  });
  function save(body: QuantityCommand) {
    void command.run(commandSignature('run.quantity.write', [runId, body]), (key) =>
      runsAPI.writeQuantity(runId, body, key)
    );
  }
  const quantities = useQuery({
    queryKey: runKeys.quantities(scopeKey, runId, dataRevision, catalogFingerprint),
    queryFn: ({ signal }) => runsAPI.quantities(runId, { signal }),
    refetchOnMount: 'always',
    refetchOnWindowFocus: 'always',
    refetchInterval: (query) =>
      query.state.data?.some((row) => row.state === 'queued' || row.state === 'running')
        ? 2000
        : false,
  });
  if (quantities.isError)
    return <LoadError error={quantities.error} onRetry={() => void quantities.refetch()} />;
  if (quantities.isPending) return <Skeleton className="h-16" />;
  if (!canEdit && !quantities.data.length) return null;
  return (
    <Card>
      <CardHeader className="flex flex-wrap items-center justify-between">
        <CardTitle>Run quantities</CardTitle>
        {canEdit && !editor && (
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setEditor({ action: 'declare', initialMethod: 'event_value:v1' })}
            >
              Add quantity
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setEditor({ action: 'declare', initialMethod: 'last:v1' })}
            >
              Add calculation
            </Button>
            <Button size="sm" onClick={() => setEditor({ action: 'declare' })}>
              Add growth rate
            </Button>
          </div>
        )}
      </CardHeader>
      <CardContent className="space-y-3">
        {command.error && <div role="alert">{command.error}</div>}
        {canEdit && editor && (
          <Suspense fallback={<Skeleton className="h-24" />}>
            {editor.action === 'remove' && editor.row ? (
              <QuantityRemoval row={editor.row} save={save} busy={command.busy} />
            ) : (
              <QuantityEditor
                quantities={quantities.data}
                initialMethod={editor.initialMethod}
                runId={runId}
                dataRevision={dataRevision}
                catalogFingerprint={catalogFingerprint}
                row={editor.row}
                save={save}
                busy={command.busy}
              />
            )}
            <Button
              variant="outline"
              size="sm"
              disabled={command.busy}
              onClick={() => {
                setEditor(null);
                command.reset();
              }}
            >
              Cancel
            </Button>
          </Suspense>
        )}
        <ul className="divide-y">
          {quantities.data.map((row) => {
            const { id, name, published, state, failure } = row;
            const calc = row.spec.calculation;
            const unsupported =
              calc.method === 'volumetric_productivity:v1' &&
              (calc.product_matrix === 'supernatant' ||
                calc.parameters.variant === 'whole_cycle' ||
                calc.parameters.variant === 'production_phase');
            return (
              <li key={id} className="space-y-1 py-3 first:pt-0 last:pb-0">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="font-medium">{name}</h3>
                  {canEdit && !editor && (
                    <div className="flex gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={command.busy || state === 'running' || state === 'queued'}
                        onClick={() => save({ action: 'recompute', current_job_id: row.job_id })}
                      >
                        Recompute
                      </Button>

                      {unsupported ? (
                        <span className="text-sm">
                          This productivity variant cannot be edited here.
                        </span>
                      ) : (
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => setEditor({ action: 'edit', row })}
                        >
                          Edit
                        </Button>
                      )}
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setEditor({ action: 'remove', row })}
                      >
                        Remove
                      </Button>
                    </div>
                  )}
                </div>
                {state !== 'succeeded' && (
                  <div role="status">
                    {humanizeCode(state)} {failure && jobFailureText(failure)}
                  </div>
                )}
                {published && (
                  <>
                    {!!published.stale_reasons.length && (
                      <div className="text-sm font-medium">
                        Previous result · Stale ·{' '}
                        {published.stale_reasons
                          .map((reason) => FRESHNESS_REASON_LABELS[reason])
                          .join(', ')}
                      </div>
                    )}
                    <QuantityResult value={published.value} />
                    {!published.stale_reasons.includes('spec_changed') && (
                      <GrowthWindowSource row={row} />
                    )}
                    {canEdit && (
                      <Suspense>
                        <QuantityRepair runId={runId} value={published.value} />
                      </Suspense>
                    )}
                    <Collapsible key={published.analysis_run_id}>
                      <CollapsibleTrigger className="min-h-7 text-sm underline underline-offset-4">
                        Plot and saved readings
                      </CollapsibleTrigger>
                      <CollapsibleContent>
                        <Suspense fallback={<Skeleton className="h-24" />}>
                          <QuantityReadings runId={runId} published={published} />
                        </Suspense>
                      </CollapsibleContent>
                    </Collapsible>
                    <time
                      dateTime={published.computed_at}
                      className="text-xs text-muted-foreground"
                    >
                      Computed {formatTimestamp(published.computed_at)}
                    </time>
                  </>
                )}
              </li>
            );
          })}
        </ul>
      </CardContent>
    </Card>
  );
}
