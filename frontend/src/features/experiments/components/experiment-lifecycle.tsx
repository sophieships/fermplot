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
  ExperimentTransitionSchema,
  type ExperimentTransition,
  type TransitionAction,
} from '@/lib/validation/experiment-actions.schema';
import type { ExperimentDetail } from '@/lib/validation/experiments.schema';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { useCurrentUser } from '@/providers/auth-provider';
import { useExperimentAction } from '../hooks/use-experiment-action';
import { designSelectClass, designTextareaClass } from '../lib/design-utils';
import { transitionAvailable, transitionLabels, transitionOperations } from '../lib/lifecycle';
import {
  ExperimentActionFeedback,
  ExperimentWriteAvailability,
} from './experiment-action-feedback';

const descriptions: Record<TransitionAction, string> = {
  start: 'Start this planned study.',
  complete: 'Save your conclusion with a fixed record of this study.',
  reopen:
    'Reopen this study for editing. Existing conclusions and completion milestones remain unchanged.',
  archive: 'Archive this study with its design, runs and history retained.',
  restore: 'Restore this study to its recorded previous state.',
  classify_legacy:
    'Declare the historical state explicitly. This does not invent start times, results or a completion milestone.',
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
  const [classification, setClassification] = useState(''),
    [restoreAs, setRestoreAs] = useState('');
  const command = useExperimentAction<ExperimentTransition>({
    allowed,
    write: (body, key, revisions, signal) =>
      experimentActionsAPI.transition(experiment.id, body, key, revisions[experiment.id], {
        signal,
      }),
    onDenied: onClose,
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
    const body =
      action === 'start'
        ? { action }
        : action === 'complete'
          ? { action, conclusion, acknowledge_incomplete: acknowledged, reason }
          : action === 'classify_legacy'
            ? { action, reason, target_status: classification }
            : action === 'restore'
              ? {
                  action,
                  reason,
                  ...(!editable.archived_from_status && restoreAs ? { restore_as: restoreAs } : {}),
                }
              : { action, reason };
    const parsed = ExperimentTransitionSchema.safeParse(body);
    if (!parsed.success) {
      command.localError(
        action === 'complete' && !acknowledged
          ? 'Acknowledge that response results are unavailable before completing this study.'
          : parsed.error.issues[0].message
      );
      return;
    }
    if (await command.submit(parsed.data, { [experiment.id]: experiment.record_revision }))
      onClose();
  }
  const latest = command.latest?.find((row) => row.id === experiment.id);
  const editable = latest ?? experiment;
  return (
    <>
      {!open && (
        <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
          Recover saved study action
        </Button>
      )}
      <Dialog open={open} onOpenChange={(next) => (next ? setOpen(true) : dismiss())}>
        <DialogContent
          className="max-h-[90dvh] overflow-y-auto sm:max-w-xl"
          onInteractOutside={(event) => event.preventDefault()}
        >
          <DialogHeader>
            <DialogTitle>{transitionLabels[action]}</DialogTitle>
            <DialogDescription>{descriptions[action]}</DialogDescription>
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
                      className={designTextareaClass}
                      required
                      maxLength={20000}
                      value={conclusion}
                      onChange={(event) => setConclusion(event.target.value)}
                    />
                  </div>
                  <label className="flex items-start gap-2 text-sm">
                    <input
                      type="checkbox"
                      className="mt-1 accent-primary"
                      checked={acknowledged}
                      onChange={(event) => setAcknowledged(event.target.checked)}
                    />
                    <span>
                      Response results are unavailable. I acknowledge this completion contains no
                      calculated response results.
                    </span>
                  </label>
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
              {action === 'restore' &&
                (editable.archived_from_status ? (
                  <p className="text-sm">Restores to {editable.archived_from_status}.</p>
                ) : (
                  <div className="space-y-1">
                    <Label htmlFor="study-restore-state">Restore as</Label>
                    <p className="text-muted-foreground text-xs">
                      The original archive has no recorded prior state. Choose explicitly.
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
              {action !== 'start' && (
                <div className="space-y-1">
                  <Label htmlFor="study-action-reason">
                    {action === 'complete'
                      ? 'Reason for completing without response results'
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
              Study actions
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
