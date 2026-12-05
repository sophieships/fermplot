'use client';

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { z } from 'zod';
import { LoadError } from '@/components/load-error';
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
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';
import { commandRefusal, SOLUTIONS_DENIED } from '../lib/run-write';
import { SolutionCopy } from './solution-copy';
import { SolutionForm } from './solution-form';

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

function SolutionStrengths({ holds, not_built }: DeclaredSolution) {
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

function SolutionContents(solution: DeclaredSolution) {
  const count = solution.additions.length;
  return (
    <>
      {count > 0 && (
        <p className="text-sm text-muted-foreground">
          {count} stated {count === 1 ? 'addition' : 'additions'}
        </p>
      )}
      <SolutionStrengths {...solution} />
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
  const [editing, setEditing] = useState<string | null>(null);
  const [removing, setRemoving] = useState<DeclaredSolution | null>(null);
  const [copying, setCopying] = useState(false);
  const queryKey = runKeys.solutions(scopeKey, runId);
  const declared = useQuery({
    queryKey,
    queryFn: ({ signal }) => runSolutionsAPI.list(runId, { signal }),
    enabled: open,
  });
  const editedSolution = declared.data?.solutions.find(({ id }) => id === editing);
  const command = useReceiptCommand({
    invalidate: [queryKey, runKeys.detail(scopeKey, runId)],
    refusal: removeRefusal,
  });

  function changeOpen(next: boolean) {
    if (command.busy) return;
    setEditing(null);
    setRemoving(null);
    setCopying(false);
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

  let title = 'Solutions';
  if (removing) title = `Remove ${removing.declaration.name}?`;
  if (editing === 'new') title = 'Declare solution';
  else if (editedSolution) title = 'Edit solution';
  if (copying) title = 'Copy solutions from another run';

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] grid-rows-[auto_minmax(0,1fr)] overflow-hidden sm:max-w-2xl">
        <DialogHeader className="px-6 sm:pl-0">
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription className="sr-only">
            View or change the declared solutions for this run.
          </DialogDescription>
        </DialogHeader>
        <div className="-m-1 overflow-y-auto p-1">
          {copying && declared.data ? (
            <SolutionCopy
              runId={runId}
              solutions={declared.data.solutions}
              onClose={() => setCopying(false)}
            />
          ) : (editing === 'new' || editedSolution) && declared.data ? (
            <SolutionForm
              runId={runId}
              existing={editedSolution ?? null}
              solutions={declared.data.solutions}
              onClose={() => setEditing(null)}
            />
          ) : removing ? (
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
          ) : declared.data ? (
            <>
              {declared.error && (
                <div className="mb-3">
                  <LoadError error={declared.error} onRetry={() => void declared.refetch()} />
                </div>
              )}
              {declared.data.solutions.length > 0 ? (
                <ul className="grid gap-3">
                  {declared.data.solutions.map((solution) => (
                    <li key={solution.id} className="grid gap-2 rounded-md border p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <h3 className="text-sm font-medium">{solution.declaration.name}</h3>
                        <div className="flex gap-2">
                          <Button
                            size="sm"
                            variant="outline"
                            aria-label={`Edit ${solution.declaration.name}`}
                            onClick={() => setEditing(solution.id)}
                          >
                            Edit
                          </Button>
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
              )}
              <DialogFooter>
                <Button variant="outline" onClick={() => setCopying(true)}>
                  Copy from another run
                </Button>
                <Button onClick={() => setEditing('new')}>Declare solution</Button>
              </DialogFooter>
            </>
          ) : declared.error ? (
            <LoadError error={declared.error} onRetry={() => void declared.refetch()} />
          ) : (
            <p role="status" className="text-sm text-muted-foreground">
              Loading solutions…
            </p>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
