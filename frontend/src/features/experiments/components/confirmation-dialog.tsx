import { useId, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { commandSignature } from '@/hooks/use-command-replay';
import { type CommandRefusal, useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type CommitConfirmation,
  experimentConfirmationsAPI,
} from '@/lib/api/endpoints/experiment-confirmations';
import type { StudyEffectsRead } from '@/lib/api/endpoints/study-results';
import { isAccessRefusal, isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode, SHARED_REFUSALS } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';
import { nonblank } from '../lib/design-utils';
import { ConfirmationHistory, PredictionFacts } from './confirmation-history';
import type { ConfirmationOffer } from './results-effects-predict';

type Receipt = Awaited<ReturnType<typeof experimentConfirmationsAPI.commit>>;

const refusalMessages: Record<string, string> = {
  ...SHARED_REFUSALS,
  confirmation_unavailable: 'This setting can no longer be committed.',
  experiment_not_editable: 'The experiment is now read-only.',
  experiment_capacity_exceeded: 'The experiment has reached its planned unit limit.',
  prepared_cohort_incomplete: 'The experiment data are incomplete.',
  prepared_cohort_over_capacity: 'The experiment is too large to evaluate.',
  prepared_payload_too_large: 'The experiment is too large to evaluate.',
  confirmation_request_too_large: 'The settings exceed the request size limit.',
};

function refusal(failure: unknown): CommandRefusal | null {
  if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure) };
  if (!isAPIError(failure) || failure.status >= 500) return null;
  const code = problemCode(failure.body);
  if (code === 'command_busy') return { error: SHARED_REFUSALS.command_busy, retain: true };
  if (
    failure.status === 412 ||
    code === 'inputs_changed' ||
    code === 'scientific_catalogue_changed'
  ) {
    return {
      conflict: true,
      error: 'The experiment or its inputs changed. Predict again and review the new values.',
    };
  }
  if (failure.status === 429)
    return { error: 'Too many requests. Try again shortly.', retain: true };
  return {
    conflict: true,
    error:
      code && Object.hasOwn(refusalMessages, code)
        ? refusalMessages[code]
        : 'The setting was refused. Check the design and predict again.',
  };
}

export function ConfirmationDialog({
  experimentId,
  offer,
  allowed,
  live,
  onDismiss,
  onDenied,
}: {
  experimentId: string;
  offer: ConfirmationOffer | null;
  allowed: boolean;
  live?: StudyEffectsRead;
  onDismiss: (discard: boolean) => void;
  onDenied: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const id = useId();
  const [open, setOpen] = useState(true);
  const recover = useRef<HTMLButtonElement>(null);
  const [position, setPosition] = useState('');
  const [label, setLabel] = useState('');
  const command = useReceiptCommand<Receipt>({
    invalidate: [
      ['experiment', scopeKey, experimentId],
      ['experiments', scopeKey],
      ['binding-runs', scopeKey],
      ['run-conditions', scopeKey],
      ['study-run-choices', scopeKey],
    ],
    refusal: (failure) => {
      if (isAccessRefusal(failure)) onDenied();
      return refusal(failure);
    },
  });
  const locked = command.busy || command.uncertain;
  const checkHistory = command.uncertain && !command.busy && !allowed;
  const history = !offer || !!command.receipt || checkHistory;
  function close() {
    if (locked && !command.receipt) setOpen(false);
    else onDismiss(command.conflict || !!command.receipt);
  }
  function commit() {
    if (!offer?.result.confirmation || !allowed || command.conflict || command.receipt) return;
    const body: CommitConfirmation = {
      ...offer.query,
      review_digest: offer.result.confirmation.review_digest,
      position: Number(position),
      label: nonblank(label),
    };
    void command.run(commandSignature('confirmation', [experimentId, offer.etag, body]), (key) =>
      experimentConfirmationsAPI.commit(experimentId, body, key, offer.etag)
    );
  }
  return (
    <>
      {!open && (
        <Button
          ref={recover}
          type="button"
          variant="outline"
          size="sm"
          onClick={() => setOpen(true)}
        >
          {command.receipt
            ? 'View saved prediction'
            : checkHistory
              ? 'Saved predictions'
              : 'Recover confirmation run'}
        </Button>
      )}
      <Dialog
        open={open}
        onOpenChange={(next) => {
          if (!next) close();
        }}
      >
        <DialogContent
          className="max-h-[90dvh] grid-cols-[minmax(0,1fr)] overflow-y-auto sm:max-w-xl"
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            recover.current?.focus();
          }}
        >
          <DialogHeader reserveCloseSpace>
            <DialogTitle>{history ? 'Saved predictions' : 'Review confirmation run'}</DialogTitle>
            <DialogDescription className="sr-only">
              {history
                ? 'Original predictions and their assigned runs'
                : 'Review the planned setting and prediction before creating a validation unit.'}
            </DialogDescription>
          </DialogHeader>
          {checkHistory && (
            <p role="alert" className="text-sm">
              The save could not be confirmed. Check saved predictions before trying again.
            </p>
          )}
          {history ? (
            <ConfirmationHistory
              experimentId={experimentId}
              live={live}
              savedRevision={command.receipt?.result.record_revision}
              onDenied={onDenied}
            />
          ) : (
            <form
              className="space-y-4"
              onSubmit={(event) => {
                event.preventDefault();
                commit();
              }}
            >
              <PredictionFacts result={offer.result} />
              <fieldset
                className="grid min-w-0 gap-3 sm:grid-cols-[8rem_1fr]"
                disabled={locked || command.conflict || !allowed}
              >
                <div className="space-y-1">
                  <Label htmlFor={id}>Unit position</Label>
                  <Input
                    id={id}
                    type="number"
                    min={1}
                    max={2147483647}
                    step={1}
                    required
                    value={position}
                    onChange={(event) => setPosition(event.target.value)}
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor={id + '-label'}>Unit label (optional)</Label>
                  <Input
                    id={id + '-label'}
                    value={label}
                    maxLength={120}
                    onChange={(event) => setLabel(event.target.value)}
                  />
                </div>
              </fieldset>
              <p className="text-sm">
                This locks the settings and prediction for one independent validation unit. Assign a
                new draft run created after saving. Unassigning it permanently closes this check.
              </p>
              {command.error && (
                <p role="alert" className="text-sm text-destructive">
                  {command.error}
                </p>
              )}
              {!allowed && (
                <p role="alert" className="text-sm">
                  Design changes are unavailable.
                </p>
              )}
              <DialogFooter>
                <Button type="button" variant="outline" onClick={close}>
                  {locked
                    ? 'Close and recover later'
                    : command.conflict
                      ? 'Close and predict again'
                      : 'Cancel'}
                </Button>
                {!command.conflict && (
                  <Button type="submit" disabled={!allowed || command.busy}>
                    {command.busy
                      ? 'Saving…'
                      : command.uncertain
                        ? 'Retry saved request'
                        : 'Create validation unit'}
                  </Button>
                )}
              </DialogFooter>
            </form>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}
