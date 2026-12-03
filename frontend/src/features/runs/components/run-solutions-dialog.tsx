'use client';

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { z } from 'zod';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type DeclaredSolution, runSolutionsAPI } from '@/lib/api/endpoints/run-solutions';
import { isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';
import { commandRefusal, SOLUTIONS_DENIED } from '../lib/run-write';

const stockInUse = z.object({
  code: z.literal('solution_in_use'),
  named_by: z.array(z.string()),
});

function removeRefusal(failure: unknown) {
  const refusal = commandRefusal(SOLUTIONS_DENIED)(failure);
  const detail =
    isAPIError(failure) && failure.status === 409 ? problemDetail(failure.body, stockInUse) : null;
  if (refusal && detail)
    return { error: `${refusal.error} Used by ${detail.named_by.join(', ')}.` };
  return refusal;
}

function SolutionContents({ holds, not_built }: DeclaredSolution) {
  if (not_built) return <p className="text-sm text-destructive">{not_built.message}</p>;
  if (!holds) return null;

  return (
    <>
      <ul className="space-y-1 text-sm">
        {(
          [
            ['g/g', holds.per_gram],
            ['g/L', holds.per_liter],
          ] as const
        ).flatMap(([unit, strengths]) =>
          Object.entries(strengths).map(([species, value]) => (
            <li key={`${unit}-${species}`}>
              {species} · {value} {unit}
            </li>
          ))
        )}
      </ul>
      {holds.without_recipe.length > 0 && (
        <p className="text-sm text-muted-foreground">
          Recipe unavailable for {holds.without_recipe.join(', ')}.
        </p>
      )}
    </>
  );
}

export function RunSolutionsDialog({
  runId,
  open,
  onOpenChange,
}: {
  runId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [removing, setRemoving] = useState<DeclaredSolution | null>(null);
  const queryKey = runKeys.solutions(scopeKey, runId);
  const declared = useQuery({
    queryKey,
    queryFn: ({ signal }) => runSolutionsAPI.list(runId, { signal }),
    enabled: open,
  });
  const command = useReceiptCommand({
    invalidate: [queryKey, runKeys.detail(scopeKey, runId)],
    refusal: removeRefusal,
  });

  function changeOpen(next: boolean) {
    if (command.busy) return;
    setRemoving(null);
    command.reset();
    onOpenChange(next);
  }

  async function remove(solutionId: string) {
    const receipt = await command.run(
      commandSignature('run.solution.remove', [runId, solutionId]),
      (key) => runSolutionsAPI.remove(runId, solutionId, key)
    );
    if (receipt) setRemoving(null);
  }

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>
            {removing ? `Remove ${removing.declaration.name}?` : 'Solutions'}
          </DialogTitle>
          <DialogDescription className="sr-only">
            View or change the declared solutions for this run.
          </DialogDescription>
        </DialogHeader>
        {removing ? (
          <>
            {command.error && (
              <p role="alert" className="text-sm text-destructive">
                {command.error}
              </p>
            )}
            <DialogFooter>
              <Button variant="outline" disabled={command.busy} onClick={() => setRemoving(null)}>
                Cancel
              </Button>
              <Button
                variant="destructive"
                disabled={command.busy}
                onClick={() => void remove(removing.id)}
              >
                Remove solution
              </Button>
            </DialogFooter>
          </>
        ) : declared.error ? (
          <p role="alert" className="text-sm text-destructive">
            {getApiErrorMessage(declared.error)}
          </p>
        ) : declared.data ? (
          declared.data.solutions.length > 0 ? (
            <ul className="grid gap-3">
              {declared.data.solutions.map((solution) => (
                <li key={solution.id} className="grid gap-2 rounded-md border p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-medium">{solution.declaration.name}</h3>
                    <Button
                      size="sm"
                      variant="outline"
                      aria-label={`Remove ${solution.declaration.name}`}
                      onClick={() => {
                        command.reset();
                        setRemoving(solution);
                      }}
                    >
                      Remove
                    </Button>
                  </div>
                  {solution.channel && (
                    <p className="text-sm text-muted-foreground">{solution.channel.name}</p>
                  )}
                  <SolutionContents {...solution} />
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">No solutions declared.</p>
          )
        ) : (
          <p role="status" className="text-sm text-muted-foreground">
            Loading solutions…
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}
