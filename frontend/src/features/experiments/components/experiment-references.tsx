import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useCallback, useState } from 'react';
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
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import type { ReferenceRun } from '@/lib/api/endpoints/experiment-actions';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import type { RunSummary } from '@/lib/api/endpoints/runs';
import { experimentEtag } from '@/lib/api/entity-tag';
import { isAccessRefusal } from '@/lib/api/errors';
import { formatTimestamp } from '@/lib/format-timestamp';
import {
  type ReferenceRunAdd,
  ReferenceRunAddSchema,
} from '@/lib/validation/experiment-actions.schema';
import { isExperimentEditable } from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useExperimentAction } from '../hooks/use-experiment-action';
import { designReadOnlyReason, REFERENCE_CAPACITY } from '../lib/design-utils';
import { DesignPageNav, DesignUnavailable } from './design-controls';
import {
  ExperimentActionFeedback,
  ExperimentWriteAvailability,
} from './experiment-action-feedback';
import { StudyRunChoice } from './study-run-choice';

// Removal names a run, not an interval. Reading the list again for each revision keeps a closed
// interval from being offered under a revision where its replacement is the active one (#1174).
function useReferencePage(
  experiment: ExperimentDetail | undefined,
  offset: number,
  includeRemoved: boolean,
  enabled: boolean
) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: [
      'experiment',
      scopeKey,
      experiment?.id,
      'references',
      experiment?.record_revision,
      offset,
      includeRemoved,
    ],
    queryFn: ({ signal }) =>
      experimentActionsAPI.references(experiment!.id, offset, includeRemoved, { signal }),
    enabled: enabled && experiment !== undefined,
    retry: false,
  });
}
function removalRefusal(
  reviewed: ReferenceRun,
  latest: ExperimentDetail,
  page: Awaited<ReturnType<typeof experimentActionsAPI.references>>
): string | null {
  if (page.etag !== experimentEtag(latest))
    return 'The experiment changed while its references were loading. Load the latest experiments again.';
  const active = page.data.references.find((item) => item.run_id === reviewed.run_id);
  if (!active) return 'This reference was already removed.';
  return active.id === reviewed.id
    ? null
    : 'This reference was removed and added again. Close this dialog and review the current reference.';
}
function ReferenceEditor({
  experiment,
  reference,
  onClose,
}: {
  experiment: ExperimentDetail;
  reference: ReferenceRun | null;
  onClose: () => void;
}) {
  const { principal, scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const capabilities = useSessionCapabilities();
  const allowed = capabilities.can('experiments.reference.write');
  const reason =
    designReadOnlyReason(experiment, principal?.active_workspace?.role) ??
    (allowed ? null : capabilities.writeUnavailableReason);
  const [open, setOpen] = useState(true),
    [run, setRun] = useState<RunSummary | null>(null);
  const [openedRevision] = useState(experiment.record_revision);
  const [label, setLabel] = useState(''),
    [position, setPosition] = useState('');
  const command = useExperimentAction<ReferenceRunAdd | { run_id: string }>({
    allowed: !reason,
    write: (body, key, revisions, signal) =>
      'label' in body
        ? experimentActionsAPI.addReference(experiment.id, body, key, revisions[experiment.id], {
            signal,
          })
        : experimentActionsAPI.removeReference(
            experiment.id,
            body.run_id,
            key,
            revisions[experiment.id],
            { signal }
          ),
    onDenied: onClose,
  });
  function dismiss() {
    if (command.pending) setOpen(false);
    else {
      command.reset();
      if (reference && command.conflict)
        void client.invalidateQueries({ queryKey: ['experiment', scopeKey, experiment.id] });
      onClose();
    }
  }
  async function save() {
    if (reason) return;
    const parsed = reference
      ? { success: true as const, data: { run_id: reference.run_id } }
      : ReferenceRunAddSchema.safeParse({ run_id: run?.id, label, position: Number(position) });
    if (!parsed.success) {
      command.localError(!run ? 'Choose a reference run.' : parsed.error.issues[0].message);
      return;
    }
    const revision = reference ? openedRevision : experiment.record_revision;
    if (await command.submit(parsed.data, { [experiment.id]: revision })) onClose();
  }
  const latest = command.latest?.find((item) => item.id === experiment.id);
  const review = useReferencePage(latest, 0, false, Boolean(reference) && command.conflict);
  const refusal =
    reference && latest && review.data ? removalRefusal(reference, latest, review.data) : null;
  return (
    <>
      {!open && (
        <Button type="button" variant="outline" size="sm" onClick={() => setOpen(true)}>
          Recover saved reference change
        </Button>
      )}
      <Dialog open={open} onOpenChange={(next) => (next ? setOpen(true) : dismiss())}>
        <DialogContent
          className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl"
          onInteractOutside={(event) => event.preventDefault()}
        >
          <DialogHeader>
            <DialogTitle>{reference ? 'Remove reference run' : 'Add reference run'}</DialogTitle>
            <DialogDescription>
              {reference
                ? 'The reference interval remains in history. The run and the experiment it belongs to stay unchanged.'
                : 'The run is not moved, and it is not treated as a control.'}
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <ExperimentWriteAvailability
              reason={reason}
              onRetry={() => void capabilities.refresh()}
            />
            {reference ? (
              <p className="break-words text-sm">
                Remove <strong>{reference.label}</strong> · {reference.run_name} from active
                references?
              </p>
            ) : (
              <fieldset disabled={command.busy || Boolean(command.pending)} className="space-y-4">
                {run ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="break-words text-sm">
                      Selected: <strong>{run.name}</strong>
                    </p>
                    <Button type="button" size="sm" variant="outline" onClick={() => setRun(null)}>
                      Choose another run
                    </Button>
                  </div>
                ) : (
                  <StudyRunChoice
                    purpose="reference"
                    selectedIds={[]}
                    excludeHomeId={experiment.id}
                    disabled={command.busy || Boolean(command.pending)}
                    onSelect={setRun}
                    onDenied={onClose}
                  />
                )}
                <div className="grid gap-3 sm:grid-cols-[1fr_7rem]">
                  <div className="space-y-1">
                    <Label htmlFor="reference-label">Reference label</Label>
                    <Input
                      id="reference-label"
                      required
                      maxLength={120}
                      value={label}
                      onChange={(event) => setLabel(event.target.value)}
                    />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="reference-order">Order</Label>
                    <Input
                      id="reference-order"
                      type="number"
                      min={1}
                      max={2147483647}
                      step={1}
                      required
                      value={position}
                      onChange={(event) => setPosition(event.target.value)}
                    />
                  </div>
                </div>
              </fieldset>
            )}
            <ExperimentActionFeedback
              command={command}
              parentIds={[experiment.id]}
              canAccept={
                !reason &&
                isExperimentEditable(latest) &&
                (!reference || (review.isSuccess && !refusal))
              }
            >
              {review.isError && (
                <LoadError error={review.error} onRetry={() => void review.refetch()} />
              )}
              {refusal && (
                <Alert variant="error">
                  <AlertDescription>{refusal}</AlertDescription>
                </Alert>
              )}
            </ExperimentActionFeedback>
            <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
              <Button type="button" variant="outline" onClick={dismiss}>
                {command.pending ? 'Close and recover later' : 'Cancel'}
              </Button>
              <Button
                type="submit"
                disabled={Boolean(reason) || command.busy || command.conflict || command.terminal}
              >
                {command.busy
                  ? 'Saving…'
                  : command.pending
                    ? 'Retry saved request'
                    : reference
                      ? 'Remove reference'
                      : 'Add reference'}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
function ReferenceSession({
  experiment,
  active,
}: {
  experiment: ExperimentDetail;
  active: boolean;
}) {
  const { principal } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  const [offset, setOffset] = useState(0),
    [includeRemoved, setIncludeRemoved] = useState(false);
  const [editor, setEditor] = useState<{ reference: ReferenceRun | null } | null>(null);
  const close = useCallback(() => setEditor(null), []);
  const query = useReferencePage(experiment, offset, includeRemoved, active);
  const denied = isAccessRefusal(query.error);
  if (denied) return <DesignUnavailable onDenied={close} />;
  const reason =
    designReadOnlyReason(experiment, principal?.active_workspace?.role) ??
    (capabilities.can('experiments.reference.write') ? null : capabilities.writeUnavailableReason);
  const atCapacity = Boolean(
    !includeRemoved && query.data && query.data.data.total >= REFERENCE_CAPACITY
  );
  return (
    <section aria-label="Reference runs" className="min-w-0 space-y-3 border-t pt-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-medium">Reference runs</h2>
        {capabilities.retains('experiments.reference.write') && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={Boolean(reason) || Boolean(editor) || atCapacity}
            onClick={() => setEditor({ reference: null })}
          >
            Add reference run
          </Button>
        )}
      </div>
      {atCapacity && !reason && capabilities.retains('experiments.reference.write') && (
        <p className="text-muted-foreground text-xs">
          An experiment can have at most{' '}
          <span className="font-mono tabular-nums">{REFERENCE_CAPACITY}</span> active references.
          Remove one to add another.
        </p>
      )}
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          className="accent-primary"
          checked={includeRemoved}
          onChange={(event) => {
            setIncludeRemoved(event.target.checked);
            setOffset(0);
          }}
        />
        Include removed references
      </label>
      {query.error ? (
        <LoadError error={query.error} onRetry={() => void query.refetch()} />
      ) : query.isPending ? (
        <p role="status" className="text-muted-foreground text-sm">
          Loading references…
        </p>
      ) : (
        <>
          {query.data.data.references.length ? (
            <ul className="divide-y rounded-md border">
              {query.data.data.references.map((reference) => (
                <li
                  key={reference.id}
                  className="flex flex-wrap items-start justify-between gap-3 p-3"
                >
                  <div className="min-w-0 space-y-1">
                    <p className="break-words text-sm font-medium">
                      {reference.position}. {reference.label}
                    </p>
                    <Link
                      className="text-primary break-words text-sm underline underline-offset-4"
                      to="/runs/$id"
                      params={{ id: reference.run_id }}
                    >
                      {reference.run_name}
                    </Link>
                    <p className="text-muted-foreground text-xs">
                      {reference.removed_at
                        ? `Removed ${formatTimestamp(reference.removed_at)}`
                        : reference.historical
                          ? 'Historical · archived run · excluded from live comparisons'
                          : 'Active reference'}
                    </p>
                  </div>
                  {!reference.removed_at && capabilities.retains('experiments.reference.write') && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={Boolean(reason) || Boolean(editor)}
                      aria-label={`Remove reference ${reference.label}`}
                      onClick={() => setEditor({ reference })}
                    >
                      Remove
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted-foreground text-sm">
              {includeRemoved ? 'No reference history.' : 'No active reference runs.'}
            </p>
          )}
          <DesignPageNav
            offset={offset}
            total={query.data.data.total}
            disabled={query.isFetching}
            label="Reference run pages"
            onChange={setOffset}
          />
        </>
      )}
      {editor && (
        <ReferenceEditor experiment={experiment} reference={editor.reference} onClose={close} />
      )}
    </section>
  );
}
export function ExperimentReferences({
  experiment,
  active,
}: {
  experiment: ExperimentDetail;
  active: boolean;
}) {
  const { scopeKey, principal, isSwitching } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  if (isSwitching) return null;
  return (
    <ReferenceSession
      key={`${scopeKey}:${principal?.active_workspace?.role}:${experiment.id}:${capabilities.retains('experiments.reference.write')}`}
      experiment={experiment}
      active={active}
    />
  );
}
