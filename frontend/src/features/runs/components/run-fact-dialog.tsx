import { type FormEvent, useId, useState } from 'react';
import { z } from 'zod';
import { ChangeReasonField } from '@/components/change-reason-field';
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
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useRunFactCatalog } from '@/hooks/use-run-fact-catalog';
import type { ClassifiedRunEvent } from '@/lib/api/endpoints/runs';
import {
  type ChangeReason,
  toRequiredChangeReasonPayload,
  validateChangeReason,
} from '@/lib/change-reason';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useRunCommand } from '../hooks/use-run-command';

const operators = ['<', '>', '<=', '>='] as const;
const criterionSchema = z.object({
  metric: z.string().trim().min(1),
  operator: z.enum(operators),
  value: z.string().trim().min(1).transform(Number).pipe(z.number().finite()),
});
const selectClass = 'h-9 w-full rounded-md border border-input bg-background px-3 text-sm';

export function RunFactDialog({
  runId,
  dataRevision,
  code: initialCode,
  event,
  onClose,
}: {
  runId: string;
  dataRevision: DataRevision;
  code: string;
  event?: ClassifiedRunEvent;
  onClose: () => void;
}) {
  const [revision] = useState(dataRevision);
  const [code, setCode] = useState(initialCode);
  const [trigger, setTrigger] = useState(event?.trigger?.kind ?? '');
  const [reason, setReason] = useState<ChangeReason | null>(null);
  const [note, setNote] = useState('');
  const [reasonError, setReasonError] = useState<string | null>(null);
  const command = useRunCommand(runId, 'Editing run facts needs the scientist role.');
  const id = useId();
  const existing = event?.trigger?.kind === 'criterion' ? event.trigger : null;
  const canTrigger = event && (code === 'transfer' || code === 'induction');
  const needsCriterion = canTrigger && trigger === 'criterion';
  const title = event ? 'Edit event kind' : 'Set operation mode';
  const catalog = useRunFactCatalog(event ? 'eventKinds' : 'operationModes');
  const selected = catalog.data?.find((row) => row.code === code);
  const [invalidCriterion, setInvalidCriterion] = useState(false);

  async function submit(form: HTMLFormElement) {
    const value = { change_reason: reason, change_reason_note: note };
    const validation = validateChangeReason(value, { required: true });
    const reasonPayload = toRequiredChangeReasonPayload(value);
    if (validation || !reasonPayload) {
      setReasonError(validation);
      return;
    }
    setReasonError(null);
    if (!event) {
      if (
        await command.updateOperationMode(
          { operation_mode: code || null, ...reasonPayload },
          revision
        )
      ) {
        onClose();
      }
      return;
    }
    const criterion = criterionSchema.safeParse(Object.fromEntries(new FormData(form)));
    if (needsCriterion && !criterion.success) {
      setInvalidCriterion(true);
      return;
    }
    const eventTrigger =
      needsCriterion && criterion.success
        ? { ...criterion.data, kind: 'criterion' as const }
        : canTrigger && trigger === 'time'
          ? { kind: 'time' as const }
          : null;
    if (
      await command.updateEvent(
        event.id,
        { event_kind: code, trigger: eventTrigger, ...reasonPayload },
        revision
      )
    ) {
      onClose();
    }
  }

  function onSubmit(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    void submit(formEvent.currentTarget);
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !command.busy) onClose();
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription className="sr-only">{event?.event_type || title}</DialogDescription>
        </DialogHeader>
        {catalog.error && (
          <LoadError error={catalog.error} onRetry={() => void catalog.refetch()} />
        )}
        <form className="grid gap-4" onSubmit={onSubmit}>
          <div className="grid gap-2">
            <Label htmlFor={`${id}-code`}>{event ? 'Kind' : 'Operation mode'}</Label>
            <select
              id={`${id}-code`}
              className={selectClass}
              disabled={!catalog.data}
              value={code}
              onChange={(e) => setCode(e.target.value)}
            >
              {!event && <option value="">Not declared</option>}
              {catalog.data
                ?.filter((row) => row.retired_at === null || row.code === code)
                .map((row) => (
                  <option key={row.code} value={row.code} disabled={row.retired_at !== null}>
                    {row.label}
                  </option>
                ))}
            </select>
          </div>
          {canTrigger && (
            <div className="grid gap-2">
              <Label htmlFor={`${id}-trigger`}>Trigger</Label>
              <select
                id={`${id}-trigger`}
                className={selectClass}
                value={trigger}
                onChange={(e) => setTrigger(e.target.value)}
              >
                <option value="">Not declared</option>
                <option value="time">Time</option>
                <option value="criterion">Measured criterion</option>
              </select>
            </div>
          )}
          {needsCriterion && (
            <div
              className="grid grid-cols-1 gap-3 sm:grid-cols-3"
              onChange={() => setInvalidCriterion(false)}
            >
              <Label className="grid">
                Metric
                <Input name="metric" defaultValue={existing?.metric} required />
              </Label>
              <Label className="grid">
                Operator
                <select className={selectClass} name="operator" defaultValue={existing?.operator}>
                  {operators.map((operator) => (
                    <option key={operator}>{operator}</option>
                  ))}
                </select>
              </Label>
              <Label className="grid">
                Value
                <Input
                  name="value"
                  type="number"
                  step="any"
                  defaultValue={existing?.value}
                  required
                />
              </Label>
            </div>
          )}
          {needsCriterion && invalidCriterion && (
            <p role="alert">Enter a metric and a finite value.</p>
          )}
          <ChangeReasonField
            idPrefix={`${id}-reason`}
            required
            disabled={command.busy}
            reason={reason}
            note={note}
            error={reasonError}
            onReasonChange={(next) => {
              setReason(next);
              if (reasonError) setReasonError(null);
            }}
            onNoteChange={(next) => {
              setNote(next);
              if (reasonError) setReasonError(null);
            }}
          />
          {command.error && (
            <p role="alert" className="text-sm text-destructive">
              {command.error}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={command.busy}>
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={
                command.busy ||
                !catalog.data ||
                (Boolean(event || code) && selected?.retired_at !== null)
              }
            >
              Save
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
