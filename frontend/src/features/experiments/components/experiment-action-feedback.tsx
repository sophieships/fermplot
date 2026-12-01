'use client';

import type { ReactNode } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { countLabel } from '@/lib/count-label';
import { isKnownExperimentStatus } from '@/lib/validation/experiments.schema';
import type { useExperimentAction } from '../hooks/use-experiment-action';

export function ExperimentActionFeedback<TBody extends object>({
  command,
  parentIds,
  canAccept,
  children,
}: {
  command: ReturnType<typeof useExperimentAction<TBody>>;
  parentIds: string[];
  canAccept: boolean;
  children?: ReactNode;
}) {
  const canAcceptRevision = canAccept && command.canAcceptLatest;
  return (
    <>
      {command.error && (
        <Alert variant={command.terminal ? 'info' : 'error'}>
          <AlertDescription>{command.error}</AlertDescription>
        </Alert>
      )}
      {command.conflict && (
        <section
          aria-label="Review latest experiments"
          className="bg-muted space-y-3 rounded-md border p-4"
        >
          <Button
            type="button"
            variant="outline"
            disabled={command.busy}
            onClick={() => void command.loadLatest(parentIds)}
          >
            Load latest experiments
          </Button>
          {command.latest && (
            <>
              <ul className="space-y-2 text-sm">
                {command.latest.map((row) => (
                  <li key={row.id} className="break-words">
                    <strong>{row.name}</strong> ·{' '}
                    {isKnownExperimentStatus(row.status) ? row.status : 'Unknown'} · revision{' '}
                    {row.record_revision} · {countLabel(row.run_count, 'experiment run')}
                  </li>
                ))}
              </ul>
              {children}
              <Button
                type="button"
                variant="outline"
                disabled={command.busy || !canAcceptRevision}
                onClick={command.acceptLatest}
              >
                Use reviewed revisions for my changes
              </Button>
              {!canAcceptRevision && (
                <p className="text-sm">This action is unavailable for the latest selection.</p>
              )}
            </>
          )}
        </section>
      )}
    </>
  );
}
export function ExperimentWriteAvailability({
  reason,
  onRetry,
}: {
  reason: string | null;
  onRetry: () => void;
}) {
  if (!reason) return null;
  return (
    <div role="status" className="space-y-2 rounded-md border p-3 text-sm">
      <p>{reason}</p>
      <Button type="button" size="sm" variant="outline" onClick={onRetry}>
        Check write availability
      </Button>
    </div>
  );
}
