'use client';

import { useCallback, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Label } from '@/components/ui/label';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { isAccessRefusal } from '@/lib/api/errors';
import { countLabel } from '@/lib/count-label';
import { textareaClass } from '@/lib/textarea-class';
import type { ExecutionMoveBatch } from '@/lib/validation/experiment-actions.schema';
import {
  type ExperimentDetail,
  isKnownExperimentStatus,
} from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useExperimentAction } from '../hooks/use-experiment-action';
import { useMoveReview } from '../hooks/use-move-review';
import { bindingDraft, runBindingLabel } from '../lib/binding-drafts';
import { designReadOnlyReason, plannedUnitLabel } from '../lib/design-utils';
import { type MoveDraft, moveParentIds, prepareMoves } from '../lib/move-drafts';
import { BindingNewUnitFields } from './binding-new-unit-fields';
import { BindingUnitSelection } from './binding-selection';
import { DesignUnavailable } from './design-controls';
import {
  ExperimentActionFeedback,
  ExperimentWriteAvailability,
} from './experiment-action-feedback';
import { ExperimentReferencePicker } from './experiment-reference-picker';
import { StudyRunChoice } from './study-run-choice';

function MoveSession({ experiment }: { experiment: ExperimentDetail }) {
  const { principal } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  const allowed = capabilities.can('experiments.move');
  const unavailable =
    designReadOnlyReason(experiment, principal?.active_workspace?.role) ??
    (allowed ? null : capabilities.writeUnavailableReason);
  const [open, setOpen] = useState(false),
    [denied, setDenied] = useState(false),
    [chooseRuns, setChooseRuns] = useState(true);
  const [rows, setRows] = useState<MoveDraft[]>([]),
    [editingId, setEditingId] = useState<string | null>(null),
    [reason, setReason] = useState('');
  const [saved, setSaved] = useState(false);
  const revision = experiment.record_revision;
  const [previousRevision, setPreviousRevision] = useState(revision);
  if (previousRevision !== revision) {
    setPreviousRevision(revision);
    setSaved(false);
  }
  const revoke = useCallback(() => {
    setDenied(true);
    setOpen(false);
    setRows([]);
    setReason('');
  }, []);
  const command = useExperimentAction<ExecutionMoveBatch>({
    allowed: !unavailable,
    resultKind: 'experiment_move',
    write: (body, key, revisions, signal) =>
      experimentActionsAPI.move({ ...body, expected_revisions: revisions }, key, { signal }),
    onDenied: revoke,
  });
  const review = useMoveReview(
    rows,
    command.latest?.map((parent) => `${parent.id}:${parent.record_revision}`).join(',') ?? '',
    open
  );
  const editing = rows.find((row) => row.run.id === editingId);
  const locked = command.busy || Boolean(command.pending);
  function update(runId: string, change: Partial<MoveDraft>) {
    if (change.experimentId !== undefined || change.run || change.unit !== undefined)
      command.invalidateReview();
    setRows((current) =>
      current.map((row) => (row.run.id === runId ? { ...row, ...change } : row))
    );
  }
  function dismiss() {
    setOpen(false);
    if (!command.pending) {
      command.reset();
      setRows([]);
      setReason('');
      setEditingId(null);
      setChooseRuns(true);
    }
  }
  function finish() {
    command.reset();
    setOpen(false);
    setRows([]);
    setReason('');
    setEditingId(null);
    setChooseRuns(true);
    setSaved(true);
  }
  async function save() {
    if (unavailable) return;
    if (command.pending) {
      if (await command.submit(command.pending.body, command.pending.revisions)) {
        finish();
      }
      return;
    }
    if (!review.data || review.error || review.isFetching) return;
    const prepared = prepareMoves(rows, reason, review.data);
    if (!prepared.ok || !prepared.body) {
      command.localError(prepared.ok ? 'Choose runs to move.' : prepared.errors.join(' '));
      return;
    }
    if (await command.submit(prepared.body, prepared.body.expected_revisions)) {
      finish();
    }
  }
  if (denied || isAccessRefusal(review.error)) return <DesignUnavailable />;
  const latestCoherent = Boolean(
    command.latest &&
      review.data &&
      command.latest.every((parent) =>
        review.data.parents.some(
          (current) =>
            current.id === parent.id && current.record_revision === parent.record_revision
        )
      )
  );
  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={Boolean(unavailable) && !command.pending}
          onClick={() => {
            setSaved(false);
            setOpen(true);
          }}
        >
          {command.pending ? 'Recover saved move' : 'Move runs between experiments'}
        </Button>
        {saved && (
          <p role="status" className="text-success text-sm">
            Run moves saved.
          </p>
        )}
      </div>
      <Dialog open={open} onOpenChange={(next) => (next ? setOpen(true) : dismiss())}>
        <DialogContent
          className="max-h-[90dvh] overflow-y-auto sm:max-w-3xl"
          onInteractOutside={(event) => event.preventDefault()}
        >
          <DialogHeader>
            <DialogTitle>Move runs between experiments</DialogTitle>
            <DialogDescription>
              All selected moves save together. The original planned units and their conditions
              remain in place.
            </DialogDescription>
          </DialogHeader>
          <form
            className="min-w-0 space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <ExperimentWriteAvailability
              reason={unavailable}
              onRetry={() => void capabilities.refresh()}
            />
            <fieldset disabled={locked} className="min-w-0 space-y-4">
              {chooseRuns ? (
                <>
                  <StudyRunChoice
                    purpose="move"
                    selectedIds={rows.map((row) => row.run.id)}
                    disabled={locked || rows.length >= 500}
                    onDenied={revoke}
                    onSelect={(run) => {
                      command.invalidateReview();
                      setRows((current) => [
                        ...current,
                        {
                          ...bindingDraft(run),
                          experimentId: null,
                          experimentName: '',
                          acknowledgeReference: false,
                        },
                      ]);
                      setEditingId(run.id);
                      setChooseRuns(false);
                    }}
                  />
                  {rows.length > 0 && (
                    <Button type="button" variant="outline" onClick={() => setChooseRuns(false)}>
                      Return to selected moves
                    </Button>
                  )}
                </>
              ) : (
                <Button
                  type="button"
                  variant="outline"
                  disabled={rows.length >= 500}
                  onClick={() => setChooseRuns(true)}
                >
                  Add another run
                </Button>
              )}
              {!chooseRuns && (
                <p role="status" className="text-muted-foreground text-xs">
                  {rows.length} of 500 runs selected
                </p>
              )}
              {rows.length > 0 && (
                <ul className="divide-y rounded-md border">
                  {rows.map((row) => (
                    <li
                      key={row.run.id}
                      className="flex flex-wrap items-start justify-between gap-2 p-3"
                    >
                      <div className="min-w-0">
                        <p className="break-words text-sm font-medium">
                          {runBindingLabel(row.run)}
                        </p>
                        <p className="text-muted-foreground break-words text-xs">
                          {row.run.experiment_id
                            ? (review.data?.parents.find(
                                (parent) => parent.id === row.run.experiment_id
                              )?.name ?? 'Source experiment')
                            : 'Unassigned'}{' '}
                          → {row.experimentName || 'Choose destination'}
                          {row.unit
                            ? ` · ${plannedUnitLabel(row.unit)}`
                            : row.destination === 'new'
                              ? ' · New planned unit'
                              : ''}
                        </p>
                      </div>
                      <div className="flex gap-2">
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            setEditingId(row.run.id);
                            setChooseRuns(false);
                          }}
                        >
                          Edit destination
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          aria-label={`Remove ${runBindingLabel(row.run)} from move`}
                          onClick={() => {
                            command.invalidateReview();
                            setRows((current) =>
                              current.filter((item) => item.run.id !== row.run.id)
                            );
                            if (editingId === row.run.id) setEditingId(null);
                          }}
                        >
                          Remove
                        </Button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
              {editing && !chooseRuns && (
                <section
                  aria-label={`Destination for ${runBindingLabel(editing.run)}`}
                  className="space-y-4 rounded-md border p-4"
                >
                  <h3 className="break-words text-sm font-medium">
                    Destination for {runBindingLabel(editing.run)}
                  </h3>
                  <ExperimentReferencePicker
                    kind="destination"
                    value={editing.experimentId}
                    label={editing.experimentName}
                    onChange={(id, label) =>
                      update(editing.run.id, {
                        experimentId: id,
                        experimentName: label,
                        unit: null,
                        destination: '',
                        acknowledgeReference: false,
                      })
                    }
                  />
                  {editing.experimentId && (
                    <>
                      <fieldset className="space-y-2">
                        <legend className="mb-2 text-sm font-medium">
                          Destination planned unit
                        </legend>
                        <label className="flex items-center gap-2 text-sm">
                          <input
                            type="radio"
                            name={`move-unit-${editing.run.id}`}
                            checked={editing.destination === 'existing'}
                            onChange={() => update(editing.run.id, { destination: 'existing' })}
                          />
                          Choose an existing unit
                        </label>
                        <label className="flex items-center gap-2 text-sm">
                          <input
                            type="radio"
                            name={`move-unit-${editing.run.id}`}
                            checked={editing.destination === 'new'}
                            onChange={() =>
                              update(editing.run.id, { destination: 'new', unit: null })
                            }
                          />
                          Create a new unit explicitly
                        </label>
                      </fieldset>
                      {editing.destination === 'existing' && (
                        <BindingUnitSelection
                          key={editing.experimentId}
                          experimentId={editing.experimentId}
                          selected={editing.unit}
                          usedIds={rows.flatMap((row) =>
                            row.run.id !== editing.run.id && row.unit ? [row.unit.id] : []
                          )}
                          allowOccupiedBy={rows.map((row) => row.run.id)}
                          disabled={locked}
                          onSelect={(unit) => update(editing.run.id, { unit })}
                          onDenied={revoke}
                        />
                      )}
                      {editing.destination === 'new' && (
                        <BindingNewUnitFields
                          draft={editing.newUnit}
                          onChange={(newUnit) => update(editing.run.id, { newUnit })}
                        />
                      )}
                      {review.data?.references[editing.experimentId]?.some(
                        (reference) => reference.run_id === editing.run.id
                      ) && (
                        <label className="flex items-start gap-2 rounded-md border p-3 text-sm">
                          <input
                            type="checkbox"
                            className="mt-1 accent-primary"
                            checked={editing.acknowledgeReference}
                            onChange={(event) =>
                              update(editing.run.id, { acknowledgeReference: event.target.checked })
                            }
                          />
                          <span>
                            This run is currently a reference in the destination. I acknowledge that
                            moving it here will close that reference interval and retain it in
                            history.
                          </span>
                        </label>
                      )}
                    </>
                  )}
                </section>
              )}
              <div className="space-y-1">
                <Label htmlFor="study-move-reason">Reason for these moves</Label>
                <textarea
                  id="study-move-reason"
                  className={textareaClass}
                  required
                  maxLength={2000}
                  value={reason}
                  onChange={(event) => setReason(event.target.value)}
                />
              </div>
            </fieldset>
            {rows.length > 0 && (
              <section aria-label="Move review" className="space-y-2 rounded-md border p-3">
                <h3 className="text-sm font-medium">Review sources and destinations</h3>
                {review.error ? (
                  <div role="alert" className="text-sm">
                    Could not verify this move selection.{' '}
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => void review.refetch()}
                    >
                      Reload move review
                    </Button>
                  </div>
                ) : review.isFetching ? (
                  <p role="status" className="text-muted-foreground text-sm">
                    Checking current homes and destination units…
                  </p>
                ) : (
                  review.data && (
                    <>
                      <ul className="space-y-1 text-xs">
                        {review.data.parents.map((parent) => (
                          <li key={parent.id} className="break-words">
                            {parent.name} ·{' '}
                            {isKnownExperimentStatus(parent.status) ? parent.status : 'Unknown'} ·
                            revision {parent.record_revision}
                          </li>
                        ))}
                      </ul>
                      {rows.map((row) => {
                        const current = review.data.runs.find((run) => run.id === row.run.id);
                        return current && current.experiment_id !== row.run.experiment_id ? (
                          <div key={row.run.id} role="alert" className="space-y-2 text-sm">
                            <p>
                              {row.run.name} now has a different home. Review this source before
                              proceeding.
                            </p>
                            <Button
                              type="button"
                              variant="outline"
                              disabled={locked}
                              onClick={() => update(row.run.id, { run: current })}
                            >
                              Use current home for {row.run.name}
                            </Button>
                          </div>
                        ) : null;
                      })}
                    </>
                  )
                )}
              </section>
            )}
            <ExperimentActionFeedback
              command={command}
              parentIds={moveParentIds(rows)}
              canAccept={!unavailable && latestCoherent && !review.error && !review.isFetching}
            >
              <p className="text-sm">
                Review the refreshed sources, units and any reference removal above before
                accepting.
              </p>
            </ExperimentActionFeedback>
            <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
              <Button type="button" variant="outline" onClick={dismiss}>
                {command.pending ? 'Close and recover later' : 'Cancel'}
              </Button>
              <Button
                type="submit"
                disabled={
                  Boolean(unavailable) ||
                  command.busy ||
                  command.conflict ||
                  command.terminal ||
                  (!command.pending &&
                    (!review.data || Boolean(review.error) || review.isFetching || !rows.length))
                }
              >
                {command.busy
                  ? 'Moving…'
                  : command.pending
                    ? 'Retry saved request'
                    : `Move ${countLabel(rows.length, 'run')}`}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
export function ExperimentMove({ experiment }: { experiment: ExperimentDetail }) {
  const { scopeKey, principal, isSwitching } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  if (isSwitching || !capabilities.retains('experiments.move')) return null;
  return (
    <MoveSession
      key={`${scopeKey}:${principal?.active_workspace?.role}:${experiment.id}`}
      experiment={experiment}
    />
  );
}
