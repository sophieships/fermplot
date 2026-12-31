import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { QuantityResult } from '@/components/quantity-result';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type QuantityCommand, type QuantityRead, runsAPI } from '@/lib/api/endpoints/runs';
import { formatTimestamp } from '@/lib/format-timestamp';
import { FRESHNESS_REASON_LABELS, reasonLabel } from '@/lib/results-display';
import { runKeys } from '@/lib/run-query-keys';
import { humanizeCode } from '@/lib/status';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { commandRefusal } from '../lib/run-write';
import { QuantityEditor, QuantityRemoval } from './quantity-editor';
import { QuantityReadings } from './quantity-readings';
import { QuantityRepair } from './quantity-repair';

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
    initialMethod?: 'event_value:v1';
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
            <Button size="sm" onClick={() => setEditor({ action: 'declare' })}>
              Add growth rate
            </Button>
          </div>
        )}
      </CardHeader>
      <CardContent className="space-y-3">
        {command.error && <div role="alert">{command.error}</div>}
        {canEdit && editor && (
          <>
            {editor.action === 'remove' && editor.row ? (
              <QuantityRemoval row={editor.row} save={save} busy={command.busy} />
            ) : (
              <QuantityEditor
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
          </>
        )}
        <ul className="divide-y">
          {quantities.data.map((row) => {
            const { id, name, published, state, failure } = row;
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

                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setEditor({ action: 'edit', row })}
                      >
                        Edit
                      </Button>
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
                    {humanizeCode(state)} {failure && reasonLabel(failure)}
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
                    <QuantityReadings
                      key={published.analysis_run_id}
                      runId={runId}
                      published={published}
                    />
                    {canEdit && <QuantityRepair runId={runId} value={published.value} />}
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
