import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { experimentMembershipAPI } from '@/lib/api/endpoints/experiment-membership';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { experimentEtag } from '@/lib/api/entity-tag';
import { countLabel } from '@/lib/count-label';
import type { ExecutionBindingBatch } from '@/lib/validation/experiment-membership.schema';
import { isExperimentEditable } from '@/lib/validation/experiments.schema';
import { type MembershipReview, readMembershipReview } from '../hooks/use-binding-reads';
import { useStudyCommand } from '../hooks/use-study-command';
import {
  BINDING_LIMIT,
  type BindingDraft,
  bindingDraft,
  confirmationBindingError,
  prepareBindings,
  runBindingLabel,
} from '../lib/binding-drafts';
import { DESIGN_PAGE_SIZE, plannedUnitLabel } from '../lib/design-utils';
import { BindingNewUnitFields, NewControlNotice } from './binding-new-unit-fields';
import { BindingReview } from './binding-review';
import { BindingRunSelection, BindingUnitSelection } from './binding-selection';
import { DesignCommandFeedback, DesignPageNav } from './design-controls';

export function ExperimentRunBinding({
  experiment,
  readOnlyReason,
  openRequest = 0,
  onPendingChange,
}: {
  experiment: Experiment;
  readOnlyReason: string | null;
  openRequest?: number;
  onPendingChange: (pending: boolean) => void;
}) {
  const [open, setOpen] = useState(false),
    [drafts, setDrafts] = useState<BindingDraft[]>([]),
    [editingId, setEditingId] = useState<string | null>(null),
    [offset, setOffset] = useState(0),
    [etag, setEtag] = useState('');
  const onDenied = useCallback(() => {
    setOpen(false);
    setDrafts([]);
    setEditingId(null);
  }, []);
  const command = useStudyCommand<MembershipReview, ExecutionBindingBatch>({
    experimentId: experiment.id,
    write: (body, key, revision, signal) =>
      experimentMembershipAPI.bind(experiment.id, body, key, revision, { signal }),
    readLatest: (signal) => readMembershipReview(experiment.id, drafts, signal),
    onDenied,
  });
  useEffect(() => onPendingChange(Boolean(command.pending)), [command.pending, onPendingChange]);
  const reset = command.reset;
  const deniedRead = useCallback(() => {
    reset();
    onDenied();
  }, [reset, onDenied]);
  const lastRequest = useRef(0);
  useEffect(() => {
    if (!openRequest || lastRequest.current === openRequest) return;
    lastRequest.current = openRequest;
    setOpen(true);
    if (!command.pending && !drafts.length) {
      reset();
      setEditingId(null);
      setOffset(0);
      setEtag(experimentEtag({ id: experiment.id, record_revision: experiment.record_revision }));
    }
  }, [
    openRequest,
    command.pending,
    drafts.length,
    reset,
    experiment.id,
    experiment.record_revision,
  ]);

  const draft = drafts.find((row) => row.run.id === editingId),
    locked = command.busy || Boolean(command.pending) || Boolean(readOnlyReason);
  const atCapacity = experiment.run_count + drafts.length >= BINDING_LIMIT;
  function begin() {
    if (!command.pending) {
      command.reset();
      setDrafts([]);
      setEditingId(null);
      setOffset(0);
      setEtag(experimentEtag({ id: experiment.id, record_revision: experiment.record_revision }));
    }
    setOpen(true);
  }
  function update(row: BindingDraft) {
    setDrafts((current) => current.map((value) => (value.run.id === row.run.id ? row : value)));
  }
  function close() {
    command.close();
    setOpen(false);
    if (!command.pending) {
      setDrafts([]);
      setEditingId(null);
    }
  }
  async function save() {
    if (readOnlyReason) return;
    const prepared = prepareBindings(drafts);
    if (!prepared.ok) {
      command.localErrors(prepared.errors);
      return;
    }
    const fresh = await command.submit(
      command.pending?.body ?? prepared.body!,
      etag,
      prepared.labels
    );
    if (fresh) {
      setOpen(false);
      setDrafts([]);
      setEditingId(null);
    }
  }
  const latest = command.latest?.data;
  const canAccept =
    !readOnlyReason &&
    isExperimentEditable(latest?.experiment) &&
    drafts.every((row) => {
      const current = latest?.runs.find((item) => item.run.id === row.run.id);
      return (
        current &&
        current.run.status !== 'archived' &&
        [null, experiment.id].includes(current.run.experiment_id ?? null) &&
        (row.destination !== 'existing' ||
          (current.unit &&
            current.unit.id === row.unit?.id &&
            !confirmationBindingError(current.unit, current.run) &&
            !current.unit.retired_at &&
            (!current.unit.current_run_id || current.unit.current_run_id === row.run.id)))
      );
    });
  if (!open)
    return (
      <div className="space-y-3">
        {(!readOnlyReason || command.pending) && (
          <Button size="sm" onClick={begin}>
            {command.pending ? 'Recover saved run assignments' : 'Assign existing runs'}
          </Button>
        )}
        <DesignCommandFeedback command={command} subject="assignments" />
      </div>
    );
  return (
    <section
      aria-label="Assign runs to planned units"
      className="min-w-0 space-y-4 rounded-lg border bg-card p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-base font-medium">Assign runs to planned units</h2>
          {experiment.status === 'planned' && (
            <p className="text-muted-foreground mt-1 text-sm">
              The first assignment starts this experiment.
            </p>
          )}
        </div>
        <Button type="button" variant="outline" size="sm" onClick={close}>
          {command.pending ? 'Close and recover later' : 'Cancel'}
        </Button>
      </div>
      {readOnlyReason && <p className="text-muted-foreground text-sm">{readOnlyReason}</p>}
      <BindingRunSelection
        selectedIds={drafts.map((row) => row.run.id)}
        disabled={locked || atCapacity || drafts.length >= BINDING_LIMIT}
        onDenied={deniedRead}
        onSelect={(run) => {
          setDrafts((current) => [...current, bindingDraft(run)]);
          setEditingId(run.id);
          setOffset(Math.floor(drafts.length / DESIGN_PAGE_SIZE) * DESIGN_PAGE_SIZE);
        }}
      />
      {atCapacity && (
        <p role="status" className="text-muted-foreground text-sm">
          This experiment has reached its limit of {BINDING_LIMIT} runs, counting this draft.
        </p>
      )}
      {drafts.length > 0 && (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <h3 className="text-sm font-medium">Choose units · {drafts.length} selected runs</h3>
          <div
            className="overflow-x-auto rounded-md border"
            role="region"
            tabIndex={0}
            aria-label="Run assignment draft"
          >
            <table className="w-full min-w-[540px] text-left text-sm">
              <caption className="sr-only">
                Selected runs and their explicitly chosen planned units
              </caption>
              <thead className="border-b text-xs text-muted-foreground">
                <tr>
                  {['Run', 'Planned unit', 'Actions'].map((label) => (
                    <th key={label} scope="col" className="p-3 font-medium">
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y">
                {drafts.slice(offset, offset + DESIGN_PAGE_SIZE).map((row) => (
                  <tr key={row.run.id}>
                    <th scope="row" className="max-w-64 p-3 font-medium break-words">
                      {runBindingLabel(row.run)}
                    </th>
                    <td className="max-w-64 p-3 break-words">
                      {row.destination === 'new'
                        ? `New unit${row.newUnit.label.trim() ? `: ${row.newUnit.label}` : ''}`
                        : row.unit
                          ? plannedUnitLabel(row.unit)
                          : 'Choose a unit'}
                    </td>
                    <td className="p-3">
                      <div className="flex gap-2">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={locked}
                          aria-label={`Choose unit for ${runBindingLabel(row.run)}`}
                          onClick={() => setEditingId(row.run.id)}
                        >
                          Choose unit
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          disabled={locked}
                          aria-label={`Remove ${runBindingLabel(row.run)} from assignment draft`}
                          onClick={() => {
                            setDrafts((current) =>
                              current.filter((item) => item.run.id !== row.run.id)
                            );
                            if (editingId === row.run.id) setEditingId(null);
                            if (offset && drafts.length - 1 <= offset)
                              setOffset(Math.max(0, offset - DESIGN_PAGE_SIZE));
                          }}
                        >
                          Remove
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <DesignPageNav
            offset={offset}
            total={drafts.length}
            label="Assignment draft pages"
            disabled={command.busy}
            onChange={setOffset}
          />
          {draft && (
            <fieldset disabled={locked} className="space-y-4 rounded-md border p-4">
              <legend className="px-1 text-sm font-medium">
                Unit for {runBindingLabel(draft.run)}
              </legend>
              <div
                role="group"
                aria-label="Planned unit destination"
                className="flex flex-wrap gap-2"
              >
                <Button
                  type="button"
                  variant={draft.destination === 'existing' ? 'default' : 'outline'}
                  size="sm"
                  aria-pressed={draft.destination === 'existing'}
                  onClick={() => update({ ...draft, destination: 'existing' })}
                >
                  Use existing planned unit
                </Button>
                <Button
                  type="button"
                  variant={draft.destination === 'new' ? 'default' : 'outline'}
                  size="sm"
                  disabled={
                    experiment.planned_unit_count +
                      drafts.filter(
                        (row) => row.destination === 'new' && row.run.id !== draft.run.id
                      ).length >=
                    BINDING_LIMIT
                  }
                  aria-pressed={draft.destination === 'new'}
                  onClick={() => update({ ...draft, destination: 'new', unit: null })}
                >
                  Create a new planned unit
                </Button>
              </div>
              {draft.destination === 'existing' && (
                <BindingUnitSelection
                  key={draft.run.id}
                  run={draft.run}
                  experimentId={experiment.id}
                  selected={draft.unit}
                  usedIds={drafts.flatMap((row) =>
                    row.run.id !== draft.run.id && row.unit ? [row.unit.id] : []
                  )}
                  disabled={locked}
                  onSelect={(unit) => update({ ...draft, unit })}
                  onDenied={deniedRead}
                />
              )}
              {draft.destination === 'new' && (
                <BindingNewUnitFields
                  draft={draft.newUnit}
                  onChange={(newUnit) => update({ ...draft, newUnit })}
                />
              )}
            </fieldset>
          )}
          {drafts.some(
            (row) => row.destination === 'new' && row.newUnit.sample_role === 'control'
          ) && <NewControlNotice experimentId={experiment.id} />}
          <DesignCommandFeedback command={command} subject="assignments" canAccept={canAccept}>
            {latest && <BindingReview review={latest} />}
          </DesignCommandFeedback>
          <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
            <Button type="button" variant="outline" onClick={close}>
              {command.pending ? 'Close and recover later' : 'Cancel'}
            </Button>
            <Button
              type="submit"
              disabled={command.busy || command.conflict || Boolean(readOnlyReason)}
            >
              {command.busy
                ? 'Assigning…'
                : command.pending
                  ? 'Retry saved assignments'
                  : `Assign ${countLabel(drafts.length, 'run')}`}
            </Button>
          </div>
        </form>
      )}
    </section>
  );
}
