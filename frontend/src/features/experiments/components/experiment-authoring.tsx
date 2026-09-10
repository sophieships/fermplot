'use client';

import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { isAPIError } from '@/lib/api/errors';
import {
  ExperimentCreateSchema,
  ExperimentTypeSchema,
  type ExperimentCreate,
  type ExperimentDetail,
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
function commandCode(error: unknown): string | null {
  if (
    !isAPIError(error) ||
    !error.body ||
    typeof error.body !== 'object' ||
    !('detail' in error.body)
  )
    return null;
  const detail = error.body.detail;
  return detail && typeof detail === 'object' && 'code' in detail && typeof detail.code === 'string'
    ? detail.code
    : null;
}
const errorMessages: Record<string, string> = {
  owner_membership_unavailable:
    'This owner is no longer an active workspace member. Choose another owner or clear the owner.',
  predecessor_cycle: 'This predecessor would create a cycle. Choose another experiment.',
  predecessor_invalid: 'An experiment cannot be its own predecessor.',
  experiment_not_editable:
    'This experiment is now completed or archived. Metadata cannot be edited.',
  experiment_legacy_unclassified:
    'An administrator must classify this legacy experiment before editing.',
  idempotency_key_mismatch:
    'The saved request could not be matched. Reload the experiment before making another change.',
};

type EditorRecovery = {
  draft: Draft;
  baseline?: ExperimentDetail;
  ownerLabel: string;
  predecessorLabel: string;
  pending: { body: Partial<ExperimentCreate>; key: string; revision?: string } | null;
  committedId: string | null;
};

function MetadataForm({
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
  const router = useRouter();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<Draft>(() => recovery.current?.draft ?? draftFrom(experiment));
  const [baseline, setBaseline] = useState(recovery.current?.baseline ?? experiment);
  const [ownerLabel, setOwnerLabel] = useState(
    recovery.current?.ownerLabel ??
      (experiment?.owner
        ? `${experiment.owner.display_name}${experiment.owner.is_active ? '' : ' (inactive)'}`
        : '')
  );
  const [predecessorLabel, setPredecessorLabel] = useState(
    recovery.current?.predecessorLabel ?? experiment?.predecessor?.name ?? ''
  );
  const [busy, setBusy] = useState(false);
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
    if (writeUnavailableReason) return;
    let command = pending;
    if (!command) {
      const submitted: Partial<Draft> = { ...draft };
      if (baseline) {
        const initial = draftFrom(baseline);
        for (const name of Object.keys(submitted) as (keyof Draft)[]) {
          const previous =
            typeof initial[name] === 'string' ? initial[name]?.trim() || null : initial[name];
          const current =
            typeof submitted[name] === 'string' ? submitted[name]?.trim() || null : submitted[name];
          if (current === previous) delete submitted[name];
        }
        if (!Object.keys(submitted).length) {
          onClose();
          return;
        }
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
      const body = parsed.data;
      command = {
        body,
        key: `ui-${crypto.randomUUID()}`,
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
              command.body,
              command.key,
              command.revision!,
              { signal: request.signal }
            )
          : await experimentsAPI.create(command.body as ExperimentCreate, command.key, {
              signal: request.signal,
            });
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
      if (!experiment) router.push(`/experiments/${current.id}`);
    } catch (failure) {
      if (!alive.current || request.signal.aborted) return;
      const code = commandCode(failure);
      if (isAPIError(failure) && [401, 403, 404].includes(failure.status)) {
        onClose();
        void queryClient.resetQueries({ queryKey: ['experiment', scopeKey] });
        void queryClient.resetQueries({ queryKey: ['experiments', scopeKey] });
        queryClient.removeQueries({ queryKey: ['experiment-reference', scopeKey] });
      } else if (committedId.current) {
        setError(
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
          'The result could not be confirmed. Retry the same saved request to safely recover its result.'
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
      if (alive.current && !request.signal.aborted) setLatest(current);
    } catch (failure) {
      if (!alive.current || request.signal.aborted) return;
      if (isAPIError(failure) && [401, 403, 404].includes(failure.status)) {
        onClose();
        void queryClient.resetQueries({ queryKey: ['experiment', scopeKey] });
        void queryClient.resetQueries({ queryKey: ['experiments', scopeKey] });
        queryClient.removeQueries({ queryKey: ['experiment-reference', scopeKey] });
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
      <fieldset disabled={busy || Boolean(pending)} className="space-y-4 disabled:opacity-70">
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
            {draft.experiment_type === 'unknown' && (
              <option value="unknown">Unclassified (existing record)</option>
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
            placeholder="What question will this study answer?"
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
          <p className="text-muted-foreground text-xs">
            Enter a program name or choose an existing one.
          </p>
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
      </fieldset>
      {error && (
        <p role="alert" className="text-error text-sm">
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
                    <dt className="font-medium">{name.replaceAll('_', ' ')}</dt>
                    <dd>
                      {name === 'owner_membership_id'
                        ? (latest.owner?.display_name ?? 'Not assigned')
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
                disabled={busy || !['planned', 'active'].includes(latest.status)}
                onClick={() => {
                  setBaseline(latest);
                  setStale(false);
                  setLatest(null);
                  setError(null);
                }}
              >
                Use latest revision and keep my draft
              </Button>
              {!['planned', 'active'].includes(latest.status) && (
                <p>This experiment is now {latest.status} and cannot be edited.</p>
              )}
            </>
          )}
        </div>
      )}
      <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
        <Button type="button" variant="outline" onClick={onDismiss}>
          {pending ? 'Close and recover later' : 'Cancel'}
        </Button>
        <Button type="submit" disabled={busy || stale || Boolean(writeUnavailableReason)}>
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

function AuthoringSession({
  experiment,
  writeUnavailableReason,
}: {
  experiment?: ExperimentDetail;
  writeUnavailableReason: string | null;
}) {
  const { principal, scopeKey, isSwitching } = useCurrentUser();
  const [open, setOpen] = useState(false);
  const recovery = useRef<EditorRecovery | null>(null);
  function dismiss() {
    if (!recovery.current?.pending) recovery.current = null;
    setOpen(false);
  }
  function finish() {
    recovery.current = null;
    setOpen(false);
  }
  const role = principal?.active_workspace?.role;
  if (isSwitching) return null;
  const editable = !experiment || ['planned', 'active'].includes(experiment.status);
  if (!editable)
    return (
      <p className="text-muted-foreground text-xs">
        {experiment.status === 'legacy'
          ? 'An administrator must classify this legacy experiment before metadata can be edited.'
          : `${experiment.status === 'completed' ? 'Completed' : 'Archived'} experiment metadata is read-only.`}
      </p>
    );
  if (!role || !['scientist', 'admin'].includes(role)) return null;
  return (
    <Dialog open={open} onOpenChange={(next) => (next ? setOpen(true) : dismiss())}>
      <DialogTrigger asChild>
        <Button
          size="sm"
          disabled={Boolean(writeUnavailableReason)}
          variant={experiment ? 'outline' : 'default'}
        >
          {recovery.current?.pending
            ? 'Recover saved request'
            : experiment
              ? 'Edit metadata'
              : 'New experiment'}
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl"
        onInteractOutside={(event) => event.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>{experiment ? 'Edit experiment metadata' : 'New experiment'}</DialogTitle>
          <DialogDescription>
            {experiment
              ? 'Save a complete metadata change to the experiment history.'
              : 'Create a planned study. Name and experiment type are required.'}
          </DialogDescription>
        </DialogHeader>
        {open && (
          <MetadataForm
            key={scopeKey}
            experiment={experiment}
            recovery={recovery}
            writeUnavailableReason={writeUnavailableReason}
            onClose={finish}
            onDismiss={dismiss}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

export function ExperimentAuthoring({ experiment }: { experiment?: ExperimentDetail }) {
  const { scopeKey, principal, isSwitching } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  const operation = experiment ? 'experiments.update' : 'experiments.create';
  const allowed = capabilities.can(operation);
  if (isSwitching) return null;
  if (!capabilities.retains(operation)) return null;
  return (
    <AuthoringSession
      key={`${scopeKey}:${principal?.active_workspace?.role}`}
      experiment={experiment}
      writeUnavailableReason={allowed ? null : capabilities.writeUnavailableReason}
    />
  );
}
