import { useQuery } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Label } from '@/components/ui/label';
import { experimentMembershipAPI } from '@/lib/api/endpoints/experiment-membership';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import type { RunSummary } from '@/lib/api/endpoints/runs';
import { experimentEtag } from '@/lib/api/entity-tag';
import { isAccessRefusal } from '@/lib/api/errors';
import { textareaClass } from '@/lib/textarea-class';
import {
  type ExecutionUnassign,
  ExecutionUnassignSchema,
} from '@/lib/validation/experiment-membership.schema';
import { isExperimentEditable } from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { type MembershipReview, readMembershipReview } from '../hooks/use-binding-reads';
import { useStudyCommand } from '../hooks/use-study-command';
import { readBoundChecks } from '../hooks/use-study-unit-selection';
import { runBindingLabel } from '../lib/binding-drafts';
import { BindingReview } from './binding-review';
import { DesignCommandFeedback, DesignUnavailable } from './design-controls';

export function ExperimentRunUnassign({
  experiment,
  run,
  readOnlyReason,
  onClose,
  onPendingChange,
  onRestoreFocus,
  onUnassigned,
}: {
  experiment: Experiment;
  run: RunSummary;
  readOnlyReason: string | null;
  onClose: () => void;
  onPendingChange: (pending: boolean) => void;
  onRestoreFocus: () => void;
  onUnassigned: () => void;
}) {
  const recoveryFocus = useRef<HTMLButtonElement | null>(null);
  const [open, setOpen] = useState(true),
    [reason, setReason] = useState('');
  const [etag] = useState(experimentEtag(experiment));
  const { scopeKey } = useCurrentUser();
  const onDenied = useCallback(() => {
    setOpen(false);
    setReason('');
    onClose();
  }, [onClose]);
  const command = useStudyCommand<MembershipReview, ExecutionUnassign>({
    experimentId: experiment.id,
    write: (body, key, revision, signal) =>
      experimentMembershipAPI.unassign(experiment.id, run.id, body, key, revision, { signal }),
    readLatest: (signal) => readMembershipReview(experiment.id, [{ run, unit: null }], signal),
    onDenied,
  });
  const checks = useQuery({
    queryKey: [
      'experiment',
      scopeKey,
      experiment.id,
      'design',
      'bound-check',
      run.id,
      command.latest?.etag ?? etag,
    ],
    queryFn: ({ signal }) => readBoundChecks(experiment.id, [run.id], signal),
    enabled: open && !command.pending,
    retry: false,
  });
  const checking = !command.pending && (!checks.data || checks.isFetching || Boolean(checks.error));
  useEffect(() => onPendingChange(Boolean(command.pending)), [command.pending, onPendingChange]);
  function close() {
    command.close();
    setOpen(false);
    if (!command.pending) onClose();
  }
  async function save() {
    if (readOnlyReason || checking) return;
    const parsed = ExecutionUnassignSchema.safeParse({ reason });
    if (!parsed.success) {
      command.localErrors(parsed.error.issues.map((issue) => issue.message));
      return;
    }
    if (await command.submit(command.pending?.body ?? parsed.data, etag, [runBindingLabel(run)])) {
      setOpen(false);
      onPendingChange(false);
      onUnassigned();
      onClose();
    }
  }
  const current = command.latest?.data.runs[0]?.run;
  const canAccept =
    !readOnlyReason &&
    !checking &&
    checks.data?.etag === command.latest?.etag &&
    Boolean(current) &&
    isExperimentEditable(command.latest?.data.experiment) &&
    current?.status !== 'running' &&
    current?.status !== 'archived' &&
    (current?.experiment_id === null || current?.experiment_id === experiment.id);
  if (isAccessRefusal(checks.error)) return <DesignUnavailable onDenied={onDenied} />;
  return (
    <>
      <Dialog
        open={open}
        onOpenChange={(value) => {
          if (value) setOpen(true);
          else close();
        }}
      >
        <DialogContent
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            if (recoveryFocus.current?.isConnected) recoveryFocus.current.focus();
            else onRestoreFocus();
          }}
          className="max-h-[85dvh] overflow-y-auto sm:max-w-2xl"
        >
          <DialogHeader>
            <DialogTitle>Unassign {runBindingLabel(run)}</DialogTitle>
            <DialogDescription>
              The run leaves this experiment. Its planned unit, conditions and assignment history
              stay in the experiment.
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            {checks.error ? (
              <LoadError error={checks.error} onRetry={() => void checks.refetch()} />
            ) : checking ? (
              <p role="status">Checking the assignment…</p>
            ) : (
              checks.data?.data.includes(run.id) && (
                <p className="text-sm text-warning">
                  Unassigning this run permanently closes its prediction check.
                </p>
              )
            )}
            <fieldset
              disabled={command.busy || Boolean(command.pending) || Boolean(readOnlyReason)}
              className="space-y-2"
            >
              <Label htmlFor="unassign-run-reason">Reason</Label>
              <textarea
                id="unassign-run-reason"
                className={textareaClass}
                maxLength={2000}
                required
                value={reason}
                onChange={(event) => setReason(event.target.value)}
              />
            </fieldset>
            {readOnlyReason && <p className="text-muted-foreground text-sm">{readOnlyReason}</p>}
            <DesignCommandFeedback command={command} subject="assignments" canAccept={canAccept}>
              {command.latest && <BindingReview review={command.latest.data} />}
            </DesignCommandFeedback>
            <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
              <Button type="button" variant="outline" onClick={close}>
                {command.pending ? 'Close and recover later' : 'Cancel'}
              </Button>
              <Button
                type="submit"
                disabled={command.busy || command.conflict || checking || Boolean(readOnlyReason)}
              >
                {command.busy
                  ? 'Unassigning…'
                  : command.pending
                    ? 'Retry saved unassignment'
                    : 'Unassign run'}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
      {!open && command.pending && (
        <Button ref={recoveryFocus} variant="outline" size="sm" onClick={() => setOpen(true)}>
          Recover unassignment of {runBindingLabel(run)}
        </Button>
      )}
    </>
  );
}
