'use client';

import { humanizeCode } from '@/lib/status';
import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import {
  SampleRoleSchema,
  DesignRoleSchema,
  ReplicateKindSchema,
  type PlannedUnit,
  type PlannedUnitPage,
} from '@/lib/validation/experiment-design.schema';
import { useStudyCommand } from '../hooks/use-study-command';
import { useDesignUnits } from '../hooks/use-design-pages';
import { prepareUnits, unitDraft, type UnitDraft } from '../lib/design-drafts';
import {
  DESIGN_PAGE_SIZE,
  UNIT_CAPACITY,
  designSelectClass,
  designTextareaClass,
  plannedUnitLabel,
} from '../lib/design-utils';
import { isExperimentAccessError } from '../lib/experiment-utils';
import {
  DesignCommandFeedback,
  DesignLoadError,
  DesignPageNav,
  DesignSaveActions,
  DesignUnavailable,
} from './design-controls';
import { DesignUnitPaste } from './design-unit-paste';

function UnitTable({
  units,
  onEdit,
  uploadHref,
}: {
  units: readonly PlannedUnit[];
  onEdit?: (unit: PlannedUnit) => void;
  uploadHref?: (unit: PlannedUnit) => string;
}) {
  return (
    <div
      className="overflow-x-auto rounded-md border bg-card"
      role="region"
      aria-label="Planned unit table"
      tabIndex={0}
    >
      <table className="w-full min-w-[880px] text-left text-sm">
        <caption className="sr-only">Planned units with declared roles and execution state</caption>
        <thead className="text-muted-foreground border-b text-xs">
          <tr>
            {[
              'Order',
              'Unit',
              'Sample role',
              'Design role',
              'Block / replicates',
              'Placement',
              'Execution',
              'State',
              ...(onEdit ? ['Actions'] : []),
            ].map((label) => (
              <th key={label} scope="col" className="px-3 py-2 font-medium">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y">
          {units.map((unit) => (
            <tr key={unit.id}>
              <td className="px-3 py-3 font-mono">{unit.position}</td>
              <th scope="row" className="max-w-56 px-3 py-3 font-medium break-words">
                {plannedUnitLabel(unit)}
                {unit.note && (
                  <p className="text-muted-foreground mt-1 text-xs font-normal">{unit.note}</p>
                )}
              </th>
              <td className="px-3 py-3">{humanizeCode(unit.sample_role)}</td>
              <td className="px-3 py-3">{humanizeCode(unit.design_role)}</td>
              <td className="max-w-56 px-3 py-3 break-words">
                <p>Block: {unit.block_label || 'Not declared'}</p>
                <p>Group: {unit.replicate_group || 'Not declared'}</p>
                <p>{humanizeCode(unit.replicate_kind)}</p>
              </td>
              <td className="px-3 py-3">{unit.placement || 'Not set'}</td>
              <td className="px-3 py-3">
                {unit.current_run_id ? (
                  <Link
                    className="text-primary underline underline-offset-4"
                    href={`/runs/${unit.current_run_id}`}
                  >
                    View execution
                  </Link>
                ) : uploadHref && !unit.retired_at ? (
                  <span className="flex flex-wrap gap-x-3">
                    Not bound
                    <Link
                      className="text-primary underline underline-offset-4"
                      href={uploadHref(unit)}
                      aria-label={`Upload a file into ${plannedUnitLabel(unit)}`}
                    >
                      Upload a file
                    </Link>
                  </span>
                ) : (
                  'Not bound'
                )}
              </td>
              <td className="px-3 py-3">{unit.retired_at ? 'Retired' : 'Active'}</td>
              {onEdit && (
                <td className="px-3 py-3">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={Boolean(unit.retired_at)}
                    aria-label={`Edit ${plannedUnitLabel(unit)}`}
                    onClick={() => onEdit(unit)}
                  >
                    Edit
                  </Button>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
export function DesignUnitsPanel({
  experimentId,
  active,
  readOnlyReason,
  onAssignRuns,
  uploadHref,
}: {
  experimentId: string;
  active: boolean;
  readOnlyReason: string | null;
  onAssignRuns?: () => void;
  uploadHref?: (unit: PlannedUnit) => string;
}) {
  const [offset, setOffset] = useState(0),
    [includeRetired, setIncludeRetired] = useState(false);
  const query = useDesignUnits(experimentId, offset, includeRetired, active),
    count = useDesignUnits(experimentId, 0, false, active);
  const [drafts, setDrafts] = useState<UnitDraft[] | null>(null),
    [editing, setEditing] = useState(false),
    [draftEtag, setDraftEtag] = useState('');
  const onDenied = useCallback(() => {
    setDrafts(null);
    setEditing(false);
  }, []);
  const command = useStudyCommand<PlannedUnitPage>({
    experimentId,
    write: (body, key, etag, signal) =>
      experimentDesignAPI.save(experimentId, 'design-units', body, key, etag, { signal }),
    readLatest: (signal) =>
      experimentDesignAPI.units(
        experimentId,
        { offset, limit: DESIGN_PAGE_SIZE, include_retired: includeRetired },
        { signal }
      ),
    onDenied,
  });
  const denied = isExperimentAccessError(query.error) || isExperimentAccessError(count.error),
    reset = command.reset;
  useEffect(() => {
    if (denied) {
      onDenied();
      reset();
    }
  }, [denied, onDenied, reset]);
  useEffect(() => {
    if (query.data && offset >= query.data.data.total && offset)
      setOffset(
        Math.max(0, Math.ceil(query.data.data.total / DESIGN_PAGE_SIZE) - 1) * DESIGN_PAGE_SIZE
      );
  }, [query.data, offset]);
  const snapshot = query.data,
    activeCount = count.data?.data.total,
    locked = editing || Boolean(command.pending);
  const atCapacity = activeCount === undefined || activeCount >= UNIT_CAPACITY;
  function begin(rows: UnitDraft[]) {
    if (!snapshot) return;
    command.reset();
    setDraftEtag(snapshot.etag);
    setDrafts(rows);
    setEditing(true);
  }
  function update(key: string, field: keyof UnitDraft, value: string | boolean) {
    setDrafts(
      (current) =>
        current?.map((row) => (row.key === key ? { ...row, [field]: value } : row)) ?? null
    );
  }
  function append(rows: UnitDraft[]) {
    if ((drafts?.length ?? 0) + rows.length > 500) {
      command.localErrors(['A batch can contain at most 500 unit changes.']);
      return;
    }
    const proposed =
      (activeCount ?? 500) +
      (drafts?.filter((row) => !row.original).length ?? 0) +
      rows.length -
      (drafts?.filter((row) => row.retire).length ?? 0);
    if (proposed > UNIT_CAPACITY && proposed > (activeCount ?? 500)) {
      command.localErrors([
        'This paste would increase the design beyond 500 active units. Retire units or paste fewer rows.',
      ]);
      return;
    }
    setDrafts((current) => [...(current ?? []), ...rows]);
  }
  async function save() {
    if (readOnlyReason) return;
    if (!drafts) return;
    const prepared = prepareUnits(drafts);
    if (!prepared.ok) {
      command.localErrors(prepared.errors);
      return;
    }
    if (!prepared.body && !command.pending) {
      setEditing(false);
      setDrafts(null);
      return;
    }
    const fresh = await command.submit(
      command.pending?.body ?? prepared.body!,
      draftEtag,
      prepared.labels
    );
    if (fresh) {
      setEditing(false);
      setDrafts(null);
      void query.refetch();
      void count.refetch();
    }
  }
  function close() {
    command.close();
    setEditing(false);
    if (!command.pending) setDrafts(null);
  }
  if (denied) return <DesignUnavailable />;
  return (
    <section aria-label="Planned units" className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-medium">Planned units</h3>
          <p className="text-muted-foreground mt-1 max-w-prose text-xs">
            A unit is a planned execution slot. Sample role, design role, block and replicate
            declarations are independent fields. Declared biological replication does not establish
            statistical independence.
          </p>
        </div>
        {activeCount !== undefined && (
          <p className="text-muted-foreground font-mono text-xs">
            {activeCount} / {UNIT_CAPACITY} active
          </p>
        )}
      </div>
      {activeCount !== undefined && activeCount > UNIT_CAPACITY && (
        <p role="status" className="text-warning text-sm">
          This historical study is over capacity. All units remain readable. Edit or retire existing
          units without increasing the active count.
        </p>
      )}
      {!readOnlyReason && onAssignRuns && (
        <Button type="button" variant="outline" size="sm" onClick={onAssignRuns}>
          Assign existing runs
        </Button>
      )}
      {readOnlyReason && <p className="text-muted-foreground text-sm">{readOnlyReason}</p>}
      {Boolean(query.error) && <DesignLoadError retry={() => void query.refetch()} />}
      {!snapshot ? (
        !query.error && (
          <p role="status" className="text-muted-foreground text-sm">
            Loading planned units…
          </p>
        )
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={includeRetired}
                disabled={locked}
                onChange={(event) => {
                  setIncludeRetired(event.target.checked);
                  setOffset(0);
                }}
              />
              Include retired units
            </label>
            <span className="flex-1" />
            {(!readOnlyReason || command.pending) && !editing && (
              <>
                {command.pending ? (
                  <Button size="sm" onClick={() => setEditing(true)}>
                    Recover saved unit batch
                  </Button>
                ) : (
                  <>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={!snapshot.data.units.some((unit) => !unit.retired_at)}
                      onClick={() =>
                        begin(
                          snapshot.data.units
                            .filter((unit) => !unit.retired_at)
                            .map((unit) => unitDraft(unit))
                        )
                      }
                    >
                      Edit page
                    </Button>
                    <Button
                      size="sm"
                      disabled={atCapacity}
                      onClick={() =>
                        begin([
                          unitDraft(undefined, (snapshot.data.units.at(-1)?.position ?? 0) + 1),
                        ])
                      }
                    >
                      Add planned unit
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={atCapacity}
                      onClick={() => begin([])}
                    >
                      Paste units
                    </Button>
                  </>
                )}
              </>
            )}
          </div>
          {!editing &&
            (snapshot.data.units.length ? (
              <UnitTable
                uploadHref={uploadHref}
                units={snapshot.data.units}
                onEdit={
                  readOnlyReason || command.pending ? undefined : (unit) => begin([unitDraft(unit)])
                }
              />
            ) : (
              <p className="text-muted-foreground rounded-md border p-6 text-sm">
                No {includeRetired ? '' : 'active '}planned units.
              </p>
            ))}
          {atCapacity && !readOnlyReason && !command.pending && (
            <p className="text-muted-foreground text-xs">
              Active capacity is {UNIT_CAPACITY} planned units. Existing units can still be edited
              or retired.
            </p>
          )}
          {editing && drafts && (
            <form
              className="space-y-4"
              onSubmit={(event) => {
                event.preventDefault();
                void save();
              }}
            >
              <fieldset
                disabled={command.busy || Boolean(command.pending) || Boolean(readOnlyReason)}
                className="space-y-4"
              >
                {drafts.map((draft, index) => (
                  <fieldset key={draft.key} className="rounded-md border bg-card p-4">
                    <legend className="px-1 text-sm font-medium">
                      {draft.original ? plannedUnitLabel(draft.original) : `New unit ${index + 1}`}
                      {draft.retire ? ' — will retire' : ''}
                    </legend>
                    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                      <div className="space-y-1">
                        <Label htmlFor={`unit-label-${draft.key}`}>Label</Label>
                        <Input
                          id={`unit-label-${draft.key}`}
                          maxLength={120}
                          disabled={draft.retire}
                          value={draft.label}
                          onChange={(event) => update(draft.key, 'label', event.target.value)}
                        />
                      </div>
                      <div className="space-y-1">
                        <Label htmlFor={`unit-position-${draft.key}`}>Order</Label>
                        <Input
                          id={`unit-position-${draft.key}`}
                          type="number"
                          min={1}
                          max={2147483647}
                          step={1}
                          required
                          disabled={draft.retire}
                          value={draft.position}
                          onChange={(event) => update(draft.key, 'position', event.target.value)}
                          className="font-mono"
                        />
                      </div>
                      {(
                        [
                          {
                            field: 'sample_role',
                            label: 'Sample role',
                            values: SampleRoleSchema.options,
                          },
                          {
                            field: 'design_role',
                            label: 'Design role',
                            values: DesignRoleSchema.options,
                          },
                          {
                            field: 'replicate_kind',
                            label: 'Replicate kind',
                            values: ReplicateKindSchema.options,
                          },
                        ] as const
                      ).map((select) => (
                        <div key={select.field} className="space-y-1">
                          <Label htmlFor={`unit-${select.field}-${draft.key}`}>
                            {select.label}
                          </Label>
                          <select
                            id={`unit-${select.field}-${draft.key}`}
                            className={designSelectClass}
                            required
                            disabled={draft.retire}
                            value={draft[select.field]}
                            onChange={(event) =>
                              update(draft.key, select.field, event.target.value)
                            }
                          >
                            {select.field === 'sample_role' && (
                              <option value="" disabled>
                                Choose explicitly
                              </option>
                            )}
                            {select.field === 'sample_role' &&
                              draft.original?.sample_role === 'unclassified' && (
                                <option value="unclassified">Unclassified (inherited)</option>
                              )}
                            {select.values.map((value) => (
                              <option key={value} value={value}>
                                {humanizeCode(value)}
                              </option>
                            ))}
                          </select>
                        </div>
                      ))}
                      {(
                        [
                          { field: 'block_label', label: 'Declared block' },
                          { field: 'replicate_group', label: 'Replicate group' },
                          { field: 'placement', label: 'Placement' },
                        ] as const
                      ).map((field) => (
                        <div key={field.field} className="space-y-1">
                          <Label htmlFor={`unit-${field.field}-${draft.key}`}>{field.label}</Label>
                          <Input
                            id={`unit-${field.field}-${draft.key}`}
                            maxLength={120}
                            disabled={draft.retire}
                            value={draft[field.field]}
                            onChange={(event) => update(draft.key, field.field, event.target.value)}
                          />
                        </div>
                      ))}
                      <div className="space-y-1 sm:col-span-2 lg:col-span-3">
                        <Label htmlFor={`unit-note-${draft.key}`}>Note</Label>
                        <textarea
                          id={`unit-note-${draft.key}`}
                          className={designTextareaClass}
                          maxLength={10000}
                          disabled={draft.retire}
                          value={draft.note}
                          onChange={(event) => update(draft.key, 'note', event.target.value)}
                        />
                      </div>
                    </div>
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      {draft.original ? (
                        <>
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={Boolean(draft.original.current_run_id)}
                            onClick={() => update(draft.key, 'retire', !draft.retire)}
                          >
                            {draft.retire ? 'Undo retirement' : 'Retire unit'}
                          </Button>
                          {draft.original.current_run_id && (
                            <p className="text-muted-foreground text-xs">
                              This unit has an execution and cannot be retired while bound.
                            </p>
                          )}
                        </>
                      ) : (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() =>
                            setDrafts(
                              (current) => current?.filter((row) => row.key !== draft.key) ?? null
                            )
                          }
                        >
                          Remove new unit
                        </Button>
                      )}
                    </div>
                  </fieldset>
                ))}
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={
                    drafts.length >= 500 ||
                    (activeCount ?? 500) +
                      drafts.filter((row) => !row.original).length -
                      drafts.filter((row) => row.retire).length >=
                      UNIT_CAPACITY
                  }
                  onClick={() =>
                    append([
                      unitDraft(undefined, Number(drafts.at(-1)?.position ?? activeCount ?? 0) + 1),
                    ])
                  }
                >
                  Add another unit
                </Button>
                <DesignUnitPaste
                  firstPosition={Number(drafts.at(-1)?.position ?? activeCount ?? 0) + 1}
                  disabled={command.busy || Boolean(command.pending)}
                  onApply={append}
                />
              </fieldset>
              <DesignCommandFeedback command={command} canAccept={!readOnlyReason}>
                {command.latest && <UnitTable units={command.latest.data.units} />}
              </DesignCommandFeedback>
              <DesignSaveActions
                busy={command.busy}
                pending={Boolean(command.pending)}
                conflict={command.conflict || Boolean(readOnlyReason)}
                onCancel={close}
              />
            </form>
          )}
          {!editing && <DesignCommandFeedback command={command} />}
          <DesignPageNav
            offset={offset}
            total={snapshot.data.total}
            disabled={locked}
            label="Planned unit pages"
            onChange={setOffset}
          />
        </>
      )}
    </section>
  );
}
