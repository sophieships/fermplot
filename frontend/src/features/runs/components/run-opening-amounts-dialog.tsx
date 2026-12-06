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
import { runOpeningAmountsAPI } from '@/lib/api/endpoints/run-opening-amounts';
import { isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';
import { commandRefusal } from '../lib/run-write';
import { TextField } from './declaration-fields';

const SPECIES_CODE = /^[a-z][a-z0-9_]*$/;
const openingRefusal = z.discriminatedUnion('code', [
  z.object({ code: z.literal('inoculation_event_missing'), inoculation_event_count: z.number() }),
  z.object({ code: z.literal('opening_amount_missing') }),
]);

function openingRefusalText(error: unknown) {
  if (!isAPIError(error)) return null;
  const detail = problemDetail(error.body, openingRefusal);
  if (!detail) return null;
  if (detail.code === 'opening_amount_missing') {
    return 'No opening assay in the window or zero declaration for this species.';
  }
  const count = detail.inoculation_event_count;
  if (count === 0) return 'No inoculation event is recorded for this run.';
  if (count === 1) return 'The inoculation event needs a time on the run clock.';
  return `This run has ${count} inoculation events. Exactly one is required.`;
}

export function RunOpeningAmountsDialog({
  runId,
  canEdit,
  onClose,
}: {
  runId: string;
  canEdit: boolean;
  onClose: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [species, setSpecies] = useState('');
  const [reason, setReason] = useState('');
  const [checked, setChecked] = useState('');
  const [removing, setRemoving] = useState<string | null>(null);
  const queryKey = runKeys.openingAmounts(scopeKey, runId);
  const declarations = useQuery({
    queryKey,
    queryFn: ({ signal }) => runOpeningAmountsAPI.list(runId, { signal }),
    staleTime: 0,
  });
  const check = useQuery({
    queryKey: runKeys.openingAmountCheck(scopeKey, runId, checked),
    queryFn: ({ signal }) => runOpeningAmountsAPI.list(runId, { signal }, checked),
    enabled: Boolean(checked),
    retry: false,
    staleTime: 0,
    meta: { handledErrorStatus: 409 },
  });
  const command = useReceiptCommand({
    invalidate: [queryKey, runKeys.detail(scopeKey, runId)],
    refusal: commandRefusal('A workspace scientist can change opening amounts.'),
  });
  const checkMessage = openingRefusalText(check.error);
  const validSpecies = SPECIES_CODE.test(species);
  const canDeclare = canEdit && validSpecies && Boolean(reason.trim()) && !command.busy;

  async function declare() {
    const body = { species, reason: reason.trim() };
    const receipt = await command.run(commandSignature('run.opening_amount.declare', body), (key) =>
      runOpeningAmountsAPI.declare(runId, body, key)
    );
    if (receipt) {
      setSpecies('');
      setReason('');
      setChecked('');
    }
  }

  async function remove(code: string) {
    const receipt = await command.run(
      commandSignature('run.opening_amount.remove', [runId, code]),
      (key) => runOpeningAmountsAPI.remove(runId, code, key)
    );
    if (receipt) setRemoving(null);
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !command.busy) onClose();
      }}
    >
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <DialogHeader reserveCloseSpace>
          <DialogTitle>
            {removing ? `Remove the ${removing} zero declaration?` : 'Opening amounts'}
          </DialogTitle>
          <DialogDescription className="sr-only">Opening amounts for this run.</DialogDescription>
        </DialogHeader>
        {command.error && (
          <p role="alert" className="text-sm text-destructive">
            {command.error}
          </p>
        )}
        {removing ? (
          <DialogFooter>
            <Button
              variant="outline"
              disabled={command.busy}
              onClick={() => {
                command.reset();
                setRemoving(null);
              }}
            >
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={command.busy}
              onClick={() => void remove(removing)}
            >
              Remove declaration
            </Button>
          </DialogFooter>
        ) : (
          <>
            {declarations.error && (
              <LoadError error={declarations.error} onRetry={() => void declarations.refetch()} />
            )}
            {declarations.isPending && <p role="status">Loading opening amounts…</p>}
            {declarations.data && declarations.data.length > 0 && (
              <ul className="grid gap-2">
                {declarations.data.map((row) => (
                  <li
                    key={row.id}
                    className="flex items-start justify-between gap-2 rounded-md border p-3 text-sm"
                  >
                    <div className="min-w-0 wrap-anywhere">
                      <h3 className="font-medium">{row.species}</h3>
                      <p>{row.reason}</p>
                    </div>
                    {canEdit && (
                      <Button
                        size="sm"
                        variant="outline"
                        aria-label={`Remove ${row.species} declaration`}
                        onClick={() => {
                          command.reset();
                          setRemoving(row.species);
                        }}
                      >
                        Remove
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            )}
            <form
              className="grid gap-3"
              onSubmit={(event) => {
                event.preventDefault();
                if (canDeclare) void declare();
              }}
            >
              <TextField
                id="opening-species"
                label="Species code"
                value={species}
                maxLength={50}
                required
                disabled={command.busy}
                onChange={(value) => {
                  setSpecies(value);
                  setChecked('');
                }}
              />
              {checked &&
                (checkMessage ? (
                  <p role="status" className="text-sm">
                    {checkMessage}
                  </p>
                ) : check.error ? (
                  <LoadError error={check.error} onRetry={() => void check.refetch()} />
                ) : (
                  <p role="status" className="text-sm">
                    {check.isFetching ? 'Checking opening…' : 'No missing prerequisite found.'}
                  </p>
                ))}
              {canEdit && (
                <TextField
                  id="opening-reason"
                  label="Reason for zero"
                  value={reason}
                  maxLength={500}
                  required
                  disabled={command.busy}
                  onChange={setReason}
                />
              )}
              <DialogFooter>
                <Button
                  type="button"
                  variant="outline"
                  disabled={!validSpecies || check.isFetching || command.busy}
                  onClick={() => {
                    if (checked === species) void check.refetch();
                    else setChecked(species);
                  }}
                >
                  Check opening
                </Button>
                {canEdit && (
                  <Button type="submit" disabled={!canDeclare}>
                    Declare zero
                  </Button>
                )}
              </DialogFooter>
            </form>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
