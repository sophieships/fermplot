import { useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { type RefObject, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import { type ExperimentUpdate, experimentsAPI } from '@/lib/api/endpoints/experiments';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import { problemCode, SHARED_REFUSALS } from '@/lib/api/problem';
import { type ChangeReason, validateChangeReason } from '@/lib/change-reason';
import { humanizeCode } from '@/lib/status';
import {
  type ExperimentCreate,
  ExperimentCreateSchema,
  ExperimentTypeSchema,
  isExperimentEditable,
  isKnownExperimentStatus,
} from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { ExperimentReferencePicker } from './experiment-reference-picker';

const typeLabels: Record<string, string> = {
  process_development: 'Process development',
  optimization: 'Optimization',
  characterization: 'Characterization',
  comparison: 'Comparison',
  other: 'Other',
  unknown: 'Unclassified',
};

type Draft = Omit<ExperimentCreate, 'experiment_type'> & {
  experiment_type: string;
};
function draftFrom(experiment?: ExperimentDetail): Draft {
  return {
    name: experiment?.name ?? '',
    objective: experiment?.objective ?? '',
    description: experiment?.description ?? '',
    experiment_type: experiment?.experiment_type ?? '',
    program: experiment?.program ?? '',
    owner_membership_id: experiment?.owner_membership_id ?? null,
    predecessor_id: experiment?.predecessor_id ?? null,
  };
}

function changedFields(draft: Draft, baseline: ExperimentDetail): Partial<Draft> {
  const initial = draftFrom(baseline);
  const changed: Partial<Draft> = { ...draft };
  for (const name of Object.keys(draft) as (keyof Draft)[]) {
    if ((draft[name]?.trim() || null) === (initial[name]?.trim() || null)) delete changed[name];
  }
  return changed;
}

function ownerLabelFrom(experiment?: ExperimentDetail): string {
  const owner = experiment?.owner;
  return owner ? `${owner.display_name}${owner.is_active ? '' : ' (inactive)'}` : '';
}

const errorMessages: Record<string, string> = {
  ...SHARED_REFUSALS,
  owner_membership_unavailable:
    'This owner is no longer an active workspace member. Choose another owner or clear the owner.',
  predecessor_cycle: 'This predecessor would create a cycle. Choose another experiment.',
  predecessor_invalid: 'An experiment cannot be its own predecessor.',
  experiment_not_editable:
    'This experiment is now completed or archived. Metadata cannot be edited.',
};

export type EditorRecovery = {
  draft: Draft;
  baseline?: ExperimentDetail;
  ownerLabel: string;
  predecessorLabel: string;
  changeReason: ChangeReason | null;
  changeReasonNote: string;
  pending: { body: ExperimentCreate | ExperimentUpdate; key: string; revision?: string } | null;
  committedId: string | null;
};

export function ExperimentMetadataForm({
  experiment,
  onClose,
  onDismiss,
  recovery,
  writeUnavailableReason,
}: {
  experiment?: ExperimentDetail;
  onClose: () => void;
  onDismiss: () => void;
  recovery: RefObject<EditorRecovery | null>;
  writeUnavailableReason: string | null;
}) {
  const { scopeKey } = useCurrentUser();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<Draft>(() => recovery.current?.draft ?? draftFrom(experiment));
  const [baseline, setBaseline] = useState(recovery.current?.baseline ?? experiment);
  const [ownerLabel, setOwnerLabel] = useState(
    recovery.current?.ownerLabel ?? ownerLabelFrom(experiment)
  );
  const [predecessorLabel, setPredecessorLabel] = useState(
    recovery.current?.predecessorLabel ?? experiment?.predecessor?.name ?? ''
  );
  const [changeReason, setChangeReason] = useState<ChangeReason | null>(
    recovery.current?.changeReason ?? null
  );
  const [changeReasonNote, setChangeReasonNote] = useState(
    recovery.current?.changeReasonNote ?? ''
  );
  const [changeReasonError, setChangeReasonError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [terminal, setTerminal] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const [latest, setLatest] = useState<ExperimentDetail | null>(null);
  const [pending, setPending] = useState<EditorRecovery['pending']>(
    recovery.current?.pending ?? null
  );
  const controller = useRef<AbortController | null>(null);
  const alive = useRef(true);
  const committedId = useRef<string | null>(recovery.current?.committedId ?? null);
  useLayoutEffect(() => {
    recovery.current = {
      draft,
      baseline,
      ownerLabel,
      predecessorLabel,
      changeReason,
      changeReasonNote,
      pending,
      committedId: committedId.current,
    };
  });
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      controller.current?.abort();
    };
  }, []);
  function field<K extends keyof Draft>(name: K, value: Draft[K]) {
    setDraft((current) => ({ ...current, [name]: value }));
    setError(null);
  }
  async function save() {
    if (writeUnavailableReason || terminal || busy || stale) return;
    let command = pending;
    if (!command) {
      const submitted = baseline ? changedFields(draft, baseline) : draft;
      if (baseline && !Object.keys(submitted).length) {
        onClose();
        return;
      }
      const parsed = (
        baseline ? ExperimentCreateSchema.partial() : ExperimentCreateSchema
      ).safeParse(submitted);
      if (!parsed.success) {
        setError(
          parsed.error.issues.map((issue) => `${issue.path.join(' ')}: ${issue.message}`).join('. ')
        );
        return;
      }
      let body: ExperimentCreate | ExperimentUpdate = parsed.data as ExperimentCreate;
      if (experiment) {
        const reasonIssue = validateChangeReason(
          { change_reason: changeReason, change_reason_note: changeReasonNote },
          { required: true }
        );
        if (reasonIssue || changeReason === null) {
          setChangeReasonError(reasonIssue ?? 'Select a change reason.');
          return;
        }
        const trimmedNote = changeReasonNote.trim();
        body = {
          ...parsed.data,
          change_reason: changeReason,
          ...(trimmedNote ? { change_reason_note: trimmedNote } : {}),
        };
      }
      command = {
        body,
        key: newIdempotencyKey(),
        revision: baseline?.record_revision,
      };
      setPending(command);
    }
    setBusy(true);
    setError(null);
    const request = new AbortController();
    controller.current = request;
    try {
      const receipt = committedId.current
        ? null
        : experiment
          ? await experimentsAPI.update(
              experiment.id,
              command.body as ExperimentUpdate,
              command.key,
              command.revision!,
              { signal: request.signal }
            )
          : await experimentsAPI.create(command.body as ExperimentCreate, command.key, {
              signal: request.signal,
            });
      if (receipt && receipt.result.kind !== 'experiment') {
        if (!alive.current || request.signal.aborted) return;
        setTerminal(true);
        setPending(null);
        setError('Your change was saved. Open the experiment list to see the result.');
        void queryClient.invalidateQueries({ queryKey: ['experiments', scopeKey] });
        if (experiment)
          void queryClient.invalidateQueries({ queryKey: ['experiment', scopeKey, experiment.id] });
        return;
      }
      committedId.current = committedId.current ?? receipt!.result.id;
      const current = await experimentsAPI.get(committedId.current, {
        signal: request.signal,
      });
      if (!alive.current || request.signal.aborted) return;
      queryClient.setQueryData(['experiment', scopeKey, current.id], current);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['experiments', scopeKey] }),
        queryClient.invalidateQueries({
          queryKey: ['experiment', scopeKey, current.id, 'activity'],
        }),
      ]);
      if (!alive.current || request.signal.aborted) return;
      onClose();
      if (!experiment) void navigate({ to: '/experiments/$id', params: { id: current.id } });
    } catch (failure) {
      if (!alive.current || request.signal.aborted) return;
      const code = isAPIError(failure) ? problemCode(failure.body) : null;
      if (isAccessRefusal(failure)) {
        onClose();
        void queryClient.resetQueries({ queryKey: ['experiment', scopeKey] });
        void queryClient.resetQueries({ queryKey: ['experiments', scopeKey] });
        queryClient.removeQueries({ queryKey: ['experiment-reference', scopeKey] });
      } else if (committedId.current) {
        setError(
          // eslint-disable-next-line no-restricted-syntax -- a command's follow-up read; the message says the change was saved.
          'Your change was saved, but the current experiment could not be loaded. Retry to load it without submitting another change.'
        );
      } else if (isAPIError(failure) && failure.status === 412) {
        setPending(null);
        setStale(true);
        setError(
          'This experiment changed since you opened it. Your draft is preserved. Load the latest version to review before saving.'
        );
      } else if (isAPIError(failure) && failure.status < 500 && code !== 'command_busy') {
        setPending(null);
        setError(
          code && errorMessages[code]
            ? errorMessages[code]
            : 'The request was rejected. Review the fields and try again.'
        );
      } else {
        setError(
          code === 'command_busy'
            ? SHARED_REFUSALS.command_busy
            : 'The result could not be confirmed. Retry the same saved request to safely recover its result.'
        );
      }
    } finally {
      if (alive.current) setBusy(false);
    }
  }
  async function loadLatest() {
    if (!experiment) return;
    setBusy(true);
    const request = new AbortController();
    controller.current = request;
    try {
      const current = await experimentsAPI.get(experiment.id, {
        signal: request.signal,
      });
      if (!alive.current || request.signal.aborted) return;
      queryClient.setQueryData(['experiment', scopeKey, current.id], current);
      setLatest(current);
    } catch (failure) {
      if (!alive.current || request.signal.aborted) return;
      if (isAccessRefusal(failure)) {
        onClose();
        void queryClient.resetQueries({ queryKey: ['experiment', scopeKey] });
        void queryClient.resetQueries({ queryKey: ['experiments', scopeKey] });
        queryClient.removeQueries({ queryKey: ['experiment-reference', scopeKey] });
        // eslint-disable-next-line no-restricted-syntax -- a conflict reload inside a command; the message says the draft is kept.
      } else setError('Could not load the latest version. Your draft is preserved; try again.');
    } finally {
      if (alive.current) setBusy(false);
    }
  }
  return (
    <form
      className="space-y-5"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      {writeUnavailableReason && (
        <p role="status" className="text-sm text-muted-foreground">
          {writeUnavailableReason}
        </p>
      )}
      <fieldset
        disabled={busy || Boolean(pending) || terminal}
        className="space-y-4 disabled:opacity-70"
      >
        <div className="space-y-1.5">
          <Label htmlFor="experiment-name">
            Name <span aria-hidden="true">*</span>
          </Label>
          <Input
            id="experiment-name"
            required
            maxLength={255}
            value={draft.name}
            onChange={(event) => field('name', event.target.value)}
            autoFocus
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="experiment-type">
            Experiment type <span aria-hidden="true">*</span>
          </Label>
          <select
            id="experiment-type"
            required
            value={draft.experiment_type}
            onChange={(event) => field('experiment_type', event.target.value)}
            className="border-input bg-background focus-visible:ring-ring h-9 w-full rounded-md border px-3 text-sm focus-visible:ring-2"
          >
            <option value="" disabled>
              Choose a type
            </option>
            {draft.experiment_type &&
              !ExperimentTypeSchema.safeParse(draft.experiment_type).success && (
                <option value={draft.experiment_type}>Unclassified (existing record)</option>
              )}
            {ExperimentTypeSchema.options.map((type) => (
              <option key={type} value={type}>
                {typeLabels[type]}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="experiment-objective">Objective</Label>
          <textarea
            className="border-input bg-background focus-visible:ring-ring min-h-24 w-full rounded-md border px-3 py-2 text-sm focus-visible:ring-2"
            id="experiment-objective"
            maxLength={10000}
            value={draft.objective ?? ''}
            onChange={(event) => field('objective', event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="experiment-description">Description</Label>
          <textarea
            className="border-input bg-background focus-visible:ring-ring min-h-24 w-full rounded-md border px-3 py-2 text-sm focus-visible:ring-2"
            id="experiment-description"
            maxLength={10000}
            value={draft.description ?? ''}
            onChange={(event) => field('description', event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="experiment-program">Program</Label>
          <Input
            id="experiment-program"
            maxLength={120}
            value={draft.program ?? ''}
            onChange={(event) => field('program', event.target.value)}
          />
          <ExperimentReferencePicker
            kind="program"
            value={draft.program || null}
            label={draft.program || ''}
            onChange={(value) => field('program', value)}
          />
        </div>
        <div className="space-y-1.5">
          <p className="text-sm font-medium">Owner</p>
          <ExperimentReferencePicker
            kind="owner"
            value={draft.owner_membership_id}
            label={ownerLabel}
            onChange={(id, label) => {
              field('owner_membership_id', id);
              setOwnerLabel(label);
            }}
          />
        </div>
        <div className="space-y-1.5">
          <p className="text-sm font-medium">Predecessor</p>
          <ExperimentReferencePicker
            kind="predecessor"
            value={draft.predecessor_id}
            label={predecessorLabel}
            excludeId={experiment?.id}
            onChange={(id, label) => {
              field('predecessor_id', id);
              setPredecessorLabel(label);
            }}
          />
        </div>
        {experiment && (
          <ChangeReasonField
            required
            reason={changeReason}
            note={changeReasonNote}
            error={changeReasonError}
            disabled={busy || Boolean(pending) || terminal}
            idPrefix="experiment-edit-change-reason"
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
      {error && (
        <p
          role={terminal ? 'status' : 'alert'}
          className={terminal ? 'text-muted-foreground text-sm' : 'text-error text-sm'}
        >
          {error}
        </p>
      )}
      {stale && (
        <div className="bg-muted space-y-3 rounded-md border p-3 text-sm">
          <Button type="button" variant="outline" disabled={busy} onClick={() => void loadLatest()}>
            Load latest version
          </Button>
          {latest && (
            <>
              <p>Latest saved metadata (revision {latest.record_revision}):</p>
              <dl className="space-y-1 break-words">
                {Object.entries(draftFrom(latest)).map(([name, value]) => (
                  <div key={name}>
                    <dt className="font-medium">{humanizeCode(name)}</dt>
                    <dd>
                      {name === 'owner_membership_id'
                        ? ownerLabelFrom(latest) || 'Not assigned'
                        : name === 'predecessor_id'
                          ? (latest.predecessor?.name ?? 'Not assigned')
                          : value || 'Not set'}
                    </dd>
                  </div>
                ))}
              </dl>
              <Button
                type="button"
                variant="outline"
                disabled={busy || !isExperimentEditable(latest)}
                onClick={() => {
                  if (!baseline || !isExperimentEditable(latest)) return;
                  const merged = { ...draftFrom(latest), ...changedFields(draft, baseline) };
                  setDraft(merged);
                  if (merged.owner_membership_id === latest.owner_membership_id) {
                    setOwnerLabel(ownerLabelFrom(latest));
                  }
                  if (merged.predecessor_id === latest.predecessor_id) {
                    setPredecessorLabel(latest.predecessor?.name ?? '');
                  }
                  setBaseline(latest);
                  setStale(false);
                  setLatest(null);
                  setError(null);
                }}
              >
                Use latest revision and keep my draft
              </Button>
              {!isExperimentEditable(latest) && (
                <p>
                  {isKnownExperimentStatus(latest.status)
                    ? `This experiment is now ${latest.status} and cannot be edited.`
                    : 'Unknown experiment status. This experiment is read-only.'}
                </p>
              )}
            </>
          )}
        </div>
      )}
      <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
        <Button type="button" variant="outline" onClick={onDismiss}>
          {terminal ? 'Close' : pending ? 'Close and recover later' : 'Cancel'}
        </Button>
        <Button
          type="submit"
          disabled={busy || stale || terminal || Boolean(writeUnavailableReason)}
        >
          {busy
            ? 'Saving…'
            : pending
              ? 'Retry saved request'
              : experiment
                ? 'Save changes'
                : 'Create planned experiment'}
        </Button>
      </div>
    </form>
  );
}
