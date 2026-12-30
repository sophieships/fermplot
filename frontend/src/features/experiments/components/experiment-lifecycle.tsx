import { useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Label } from '@/components/ui/label';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import {
  type ChangeReason,
  toChangeReasonPayload,
  validateChangeReason,
} from '@/lib/change-reason';
import { textareaClass } from '@/lib/textarea-class';
import {
  CompletionAcknowledgmentDetailSchema,
  type CompletionAcknowledgmentReason,
  type ExperimentTransition,
  ExperimentTransitionSchema,
  type TransitionAction,
} from '@/lib/validation/experiment-actions.schema';
import { ArchivedFromStatusSchema } from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useCompletionWarnings } from '../hooks/use-completion-warnings';
import { useExperimentAction } from '../hooks/use-experiment-action';
import { INCOMPLETE_REASON_LABELS } from '../lib/completion-display';
import { designSelectClass } from '../lib/design-utils';
import { transitionAvailable, transitionLabels, transitionOperations } from '../lib/lifecycle';
import {
  ExperimentActionFeedback,
  ExperimentWriteAvailability,
} from './experiment-action-feedback';

const descriptions: Partial<Record<TransitionAction, string>> = {
  complete: 'Completing fixes a record of this experiment.',
  reopen: 'Existing conclusions and completion milestones remain unchanged.',
  archive: 'The design, runs and history are retained.',
};
function warningChanges(
  reviewed: readonly CompletionAcknowledgmentReason[],
  current: readonly CompletionAcknowledgmentReason[]
): string[] {
  return [
    ...current
      .filter((code) => !reviewed.includes(code))
      .map((code) => `New warning: ${INCOMPLETE_REASON_LABELS[code]}`),
    ...reviewed
      .filter((code) => !current.includes(code))
      .map((code) => `Resolved warning: ${INCOMPLETE_REASON_LABELS[code]}`),
  ];
}
function TransitionDialog({
  experiment,
  action,
  onClose,
}: {
  experiment: ExperimentDetail;
  action: TransitionAction;
  onClose: () => void;
}) {
  const capabilities = useSessionCapabilities();
  const allowed = capabilities.can(transitionOperations[action]);
  const [open, setOpen] = useState(true);
  const [reason, setReason] = useState(''),
    [conclusion, setConclusion] = useState('');
  const [acknowledgedWarnings, setAcknowledgedWarnings] = useState<
    CompletionAcknowledgmentReason[] | null
  >(null);
  const [incomplete, setIncomplete] = useState<CompletionAcknowledgmentReason[] | null>(null);
  const [restoreAs, setRestoreAs] = useState('');
  const [changeReason, setChangeReason] = useState<ChangeReason | null>(null);
  const [changeReasonNote, setChangeReasonNote] = useState('');
  const [changeReasonError, setChangeReasonError] = useState<string | null>(null);
  const needsChangeReason = action === 'archive' || action === 'restore' || action === 'reopen';
  const command = useExperimentAction<ExperimentTransition>({
    allowed,
    write: (body, key, revisions, signal) =>
      experimentActionsAPI.transition(experiment.id, body, key, revisions[experiment.id], {
        signal,
      }),
    onDenied: onClose,
    onRefused: (detail) => {
      const parsed = CompletionAcknowledgmentDetailSchema.safeParse(detail);
      if (parsed.success) {
        setIncomplete(parsed.data.reasons);
        setAcknowledgedWarnings(null);
      }
    },
  });
  const latest = command.latest?.find((row) => row.id === experiment.id);
  const reviewsWarnings = action === 'complete' && command.conflict && incomplete !== null;
  const latestWarnings = useCompletionWarnings(latest, reviewsWarnings);
  const [loadedWarnings, setLoadedWarnings] = useState(latestWarnings.data);
  if (latestWarnings.data && latestWarnings.data !== loadedWarnings) {
    setLoadedWarnings(latestWarnings.data);
    setIncomplete(latestWarnings.data);
  }
  const hasWarnings = Boolean(incomplete?.length);
  const changes = acknowledgedWarnings
    ? warningChanges(acknowledgedWarnings, incomplete ?? [])
    : [];
  const acknowledged = hasWarnings && acknowledgedWarnings !== null && changes.length === 0;
  function dismiss() {
    if (command.pending) setOpen(false);
    else {
      command.reset();
      onClose();
    }
  }
  async function save() {
    if (!allowed) return;
    if (action === 'complete' && hasWarnings && !acknowledged) {
      command.localError('Acknowledge the incomplete response evidence listed above.');
      return;
    }
    if (needsChangeReason) {
      const reasonIssue = validateChangeReason(
        { change_reason: changeReason, change_reason_note: changeReasonNote },
        { required: true }
      );
      if (reasonIssue) {
        setChangeReasonError(reasonIssue);
        return;
      }
    }
    const changeReasonPayload = needsChangeReason
      ? toChangeReasonPayload({
          change_reason: changeReason,
          change_reason_note: changeReasonNote,
        })
      : {};
    const body =
      action === 'start'
        ? { action }
        : action === 'complete'
          ? {
              action,
              conclusion,
              ...(acknowledged ? { acknowledge_incomplete: true, reason } : {}),
            }
          : action === 'restore'
            ? {
                action,
                reason,
                ...(!archivedFrom && restoreAs ? { restore_as: restoreAs } : {}),
                ...changeReasonPayload,
              }
            : { action, reason, ...changeReasonPayload };
    const parsed = ExperimentTransitionSchema.safeParse(body);
    if (!parsed.success) {
      command.localError(parsed.error.issues[0].message);
      return;
    }
    if (await command.submit(parsed.data, { [experiment.id]: experiment.record_revision }))
      onClose();
  }
  const editable = latest ?? experiment;
  const archivedFrom = ArchivedFromStatusSchema.safeParse(editable.archived_from_status).data;
  const needsReason = action === 'complete' ? hasWarnings : action !== 'start';
  return (
    <>
      {!open && (
        <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
          Recover saved experiment action
        </Button>
      )}
      <Dialog open={open} onOpenChange={(next) => (next ? setOpen(true) : dismiss())}>
        <DialogContent
          className="max-h-[90dvh] overflow-y-auto sm:max-w-xl"
          onInteractOutside={(event) => event.preventDefault()}
        >
          <DialogHeader>
            <DialogTitle>{transitionLabels[action]}</DialogTitle>
            <DialogDescription className={descriptions[action] ? undefined : 'sr-only'}>
              {descriptions[action] ?? transitionLabels[action]}
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <p className="break-words text-sm">
              <strong>{experiment.name}</strong> · {experiment.status}
            </p>
            <ExperimentWriteAvailability
              reason={allowed ? null : capabilities.writeUnavailableReason}
              onRetry={() => void capabilities.refresh()}
            />
            <fieldset disabled={command.busy || Boolean(command.pending)} className="space-y-4">
              {action === 'complete' && (
                <>
                  <div className="space-y-1">
                    <Label htmlFor="study-conclusion">Conclusion</Label>
                    <textarea
                      id="study-conclusion"
                      className={textareaClass}
                      required
                      maxLength={20000}
                      value={conclusion}
                      onChange={(event) => setConclusion(event.target.value)}
                    />
                  </div>
                  {incomplete && hasWarnings && (
                    <div className="space-y-2 rounded-md border p-3">
                      <p className="text-sm font-medium">
                        This experiment&apos;s evidence is incomplete:
                      </p>
                      <ul className="list-disc space-y-1 pl-5 text-sm">
                        {incomplete.map((code) => (
                          <li key={code}>{INCOMPLETE_REASON_LABELS[code]}</li>
                        ))}
                      </ul>
                      <label className="flex items-start gap-2 text-sm">
                        <input
                          type="checkbox"
                          className="mt-1 accent-primary"
                          checked={acknowledged}
                          onChange={(event) =>
                            setAcknowledgedWarnings(event.target.checked ? incomplete : null)
                          }
                        />
                        <span>
                          I acknowledge that this completion freezes the incomplete evidence listed
                          above.
                        </span>
                      </label>
                    </div>
                  )}
                </>
              )}
              {action === 'restore' &&
                (archivedFrom ? (
                  <p className="text-sm">Restores to {archivedFrom}.</p>
                ) : (
                  <div className="space-y-1">
                    <Label htmlFor="study-restore-state">Restore as</Label>
                    <p className="text-muted-foreground text-xs">
                      {editable.archived_from_status === null
                        ? 'The original archive has no recorded prior state.'
                        : 'The prior state is unknown.'}
                    </p>
                    <select
                      id="study-restore-state"
                      className={designSelectClass}
                      required
                      value={restoreAs}
                      onChange={(event) => setRestoreAs(event.target.value)}
                    >
                      <option value="" disabled>
                        Choose a state
                      </option>
                      <option value="planned">Planned</option>
                      <option value="active">Active</option>
                    </select>
                  </div>
                ))}
              {needsReason && (
                <div className="space-y-1">
                  <Label htmlFor="study-action-reason">
                    {action === 'complete'
                      ? 'Reason for completing with incomplete response evidence'
                      : 'Reason'}
                  </Label>
                  <textarea
                    id="study-action-reason"
                    className={textareaClass}
                    required
                    maxLength={2000}
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                  />
                </div>
              )}
              {needsChangeReason && (
                <ChangeReasonField
                  required
                  reason={changeReason}
                  note={changeReasonNote}
                  error={changeReasonError}
                  disabled={command.busy || Boolean(command.pending)}
                  idPrefix="study-transition-change-reason"
                  onReasonChange={(next) => {
                    setChangeReason(next);
                    setChangeReasonError(null);
                  }}
                  onNoteChange={(next) => {
                    setChangeReasonNote(next);
                    setChangeReasonError(null);
                  }}
                />
              )}
            </fieldset>
            <ExperimentActionFeedback
              command={command}
              parentIds={[experiment.id]}
              canAccept={
                allowed &&
                Boolean(latest && transitionAvailable(latest, action)) &&
                (!reviewsWarnings || (latestWarnings.isSuccess && (!hasWarnings || acknowledged)))
              }
            >
              {latestWarnings.isError && (
                <LoadError
                  error={latestWarnings.error}
                  onRetry={() => void latestWarnings.refetch()}
                />
              )}
              {changes.length > 0 && (
                <Alert variant="error">
                  <AlertDescription>
                    <p>
                      {hasWarnings
                        ? 'The completion warnings changed. Acknowledge the current list above.'
                        : 'The completion warnings were resolved.'}
                    </p>
                    <ul className="list-disc space-y-1 pl-5">
                      {changes.map((change) => (
                        <li key={change}>{change}</li>
                      ))}
                    </ul>
                  </AlertDescription>
                </Alert>
              )}
            </ExperimentActionFeedback>
            <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
              <Button type="button" variant="outline" onClick={dismiss}>
                {command.pending ? 'Close and recover later' : 'Cancel'}
              </Button>
              <Button
                type="submit"
                disabled={
                  !allowed ||
                  command.busy ||
                  command.conflict ||
                  command.terminal ||
                  (!command.pending && !transitionAvailable(editable, action))
                }
              >
                {command.busy
                  ? 'Saving…'
                  : command.pending
                    ? 'Retry saved request'
                    : transitionLabels[action]}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
function LifecycleSession({ experiment }: { experiment: ExperimentDetail }) {
  const capabilities = useSessionCapabilities();
  const [action, setAction] = useState<TransitionAction | null>(null);
  const actions = (Object.keys(transitionLabels) as TransitionAction[]).filter(
    (item) =>
      transitionAvailable(experiment, item) && capabilities.retains(transitionOperations[item])
  );
  const retainedAction = action && capabilities.retains(transitionOperations[action]);
  if (action && !retainedAction) setAction(null);
  return (
    <>
      {actions.length > 0 && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="sm">
              Experiment actions
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {actions.map((item) => (
              <DropdownMenuItem
                key={item}
                disabled={!capabilities.can(transitionOperations[item]) || Boolean(action)}
                onSelect={() => setAction(item)}
              >
                {transitionLabels[item]}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      {retainedAction && (
        <TransitionDialog experiment={experiment} action={action} onClose={() => setAction(null)} />
      )}
    </>
  );
}
export function ExperimentLifecycle({ experiment }: { experiment: ExperimentDetail }) {
  const { scopeKey, principal, isSwitching } = useCurrentUser();
  if (isSwitching) return null;
  return (
    <LifecycleSession
      key={`${scopeKey}:${principal?.active_workspace?.role}:${experiment.id}`}
      experiment={experiment}
    />
  );
}
