'use client';

import { useEffect, useState } from 'react';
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
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import {
  CompletionAcknowledgmentDetailSchema,
  ExperimentTransitionSchema,
  type CompletionAcknowledgmentReason,
  type ExperimentTransition,
  type TransitionAction,
} from '@/lib/validation/experiment-actions.schema';
import type { ExperimentDetail } from '@/lib/validation/experiments.schema';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { useCurrentUser } from '@/providers/auth-provider';
import { useExperimentAction } from '../hooks/use-experiment-action';
import { INCOMPLETE_REASON_LABELS } from '../lib/completion-display';
import { designSelectClass, designTextareaClass } from '../lib/design-utils';
import { transitionAvailable, transitionLabels, transitionOperations } from '../lib/lifecycle';
import {
  ExperimentActionFeedback,
  ExperimentWriteAvailability,
} from './experiment-action-feedback';

const descriptions: Partial<Record<TransitionAction, string>> = {
  complete: 'Completing fixes a record of this experiment.',
  reopen: 'Existing conclusions and completion milestones remain unchanged.',
  archive: 'The design, runs and history are retained.',
  classify_legacy: 'A completed classification records a completion milestone dated now.',
};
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
  const [acknowledged, setAcknowledged] = useState(false);
  const [incomplete, setIncomplete] = useState<CompletionAcknowledgmentReason[] | null>(null);
  const [classification, setClassification] = useState(''),
    [restoreAs, setRestoreAs] = useState(''),
    [restoreTo, setRestoreTo] = useState('');
  const completing =
    action === 'complete' ||
    (action === 'classify_legacy' &&
      (classification === 'completed' || (classification === 'archived' && restoreTo === 'completed')));
  const command = useExperimentAction<ExperimentTransition>({
    allowed,
    write: (body, key, revisions, signal) =>
      experimentActionsAPI.transition(experiment.id, body, key, revisions[experiment.id], {
        signal,
      }),
    onDenied: onClose,
    onRefused: (detail) => {
      const parsed = CompletionAcknowledgmentDetailSchema.safeParse(detail);
      if (parsed.success) setIncomplete(parsed.data.reasons);
    },
  });
  function dismiss() {
    if (command.pending) setOpen(false);
    else {
      command.reset();
      onClose();
    }
  }
  async function save() {
    if (!allowed) return;
    if (completing && incomplete && !acknowledged) {
      command.localError('Acknowledge the incomplete response evidence listed above.');
      return;
    }
    const body =
      action === 'start'
        ? { action }
        : action === 'complete'
          ? {
              action,
              conclusion,
              ...(acknowledged ? { acknowledge_incomplete: true, reason } : {}),
            }
          : action === 'classify_legacy'
            ? {
                action,
                reason,
                target_status: classification,
                ...(classification === 'archived' ? { archived_from_status: restoreTo } : {}),
                ...(completing ? { conclusion } : {}),
                ...(completing && acknowledged ? { acknowledge_incomplete: true } : {}),
              }
            : action === 'restore'
              ? {
                  action,
                  reason,
                  ...(!editable.archived_from_status && restoreAs ? { restore_as: restoreAs } : {}),
                }
              : { action, reason };
    const parsed = ExperimentTransitionSchema.safeParse(body);
    if (!parsed.success) {
      command.localError(parsed.error.issues[0].message);
      return;
    }
    if (await command.submit(parsed.data, { [experiment.id]: experiment.record_revision }))
      onClose();
  }
  const latest = command.latest?.find((row) => row.id === experiment.id);
  const editable = latest ?? experiment;
  const needsReason = action === 'complete' ? incomplete !== null : action !== 'start';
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
              {completing && (
                <>
                  <div className="space-y-1">
                    <Label htmlFor="study-conclusion">Conclusion</Label>
                    <textarea
                      id="study-conclusion"
                      className={designTextareaClass}
                      required
                      maxLength={20000}
                      value={conclusion}
                      onChange={(event) => setConclusion(event.target.value)}
                    />
                  </div>
                  {incomplete && (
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
                          onChange={(event) => setAcknowledged(event.target.checked)}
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
              {action === 'classify_legacy' && (
                <div className="space-y-1">
                  <Label htmlFor="study-classification">Historical state</Label>
                  <select
                    id="study-classification"
                    className={designSelectClass}
                    value={classification}
                    required
                    onChange={(event) => setClassification(event.target.value)}
                  >
                    <option value="" disabled>
                      Choose the historical state
                    </option>
                    {['planned', 'active', 'completed', 'archived'].map((state) => (
                      <option key={state} value={state}>
                        {state}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              {action === 'classify_legacy' && classification === 'archived' && (
                <div className="space-y-1">
                  <Label htmlFor="study-restore-to">Restores to</Label>
                  <select
                    id="study-restore-to"
                    className={designSelectClass}
                    value={restoreTo}
                    required
                    onChange={(event) => setRestoreTo(event.target.value)}
                  >
                    <option value="" disabled>
                      Choose a state
                    </option>
                    {['planned', 'active', 'completed'].map((state) => (
                      <option key={state} value={state}>
                        {state}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              {action === 'restore' &&
                (editable.archived_from_status ? (
                  <p className="text-sm">Restores to {editable.archived_from_status}.</p>
                ) : (
                  <div className="space-y-1">
                    <Label htmlFor="study-restore-state">Restore as</Label>
                    <p className="text-muted-foreground text-xs">
                      The original archive has no recorded prior state.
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
                    className={designTextareaClass}
                    required
                    maxLength={2000}
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                  />
                </div>
              )}
            </fieldset>
            <ExperimentActionFeedback
              command={command}
              parentIds={[experiment.id]}
              canAccept={allowed && Boolean(latest && transitionAvailable(latest, action))}
            />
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
  useEffect(() => {
    if (action && !retainedAction) setAction(null);
  }, [action, retainedAction]);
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
