import { Link, type LinkOptions } from '@tanstack/react-router';
import { useCallback, useEffect, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { RunSetupButton } from '@/features/runs';
import type { PlannedUnit, PlannedUnitPage } from '@/lib/api/endpoints/experiment-design';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { isAccessRefusal } from '@/lib/api/errors';
import { humanizeCode } from '@/lib/status';
import type { UnitBatch } from '@/lib/validation/experiment-design.schema';
import { useDesignBatchEditor } from '../hooks/use-design-batch-editor';
import { useDesignUnits } from '../hooks/use-design-pages';
import { useStudyCommand } from '../hooks/use-study-command';
import { prepareUnits, type UnitDraft, unitDraft } from '../lib/design-drafts';
import {
  confirmationStatus,
  DESIGN_PAGE_SIZE,
  plannedUnitLabel,
  UNIT_CAPACITY,
} from '../lib/design-utils';
import { ControlChangeReview } from './control-change-review';
import {
  DesignCommandFeedback,
  DesignPageNav,
  DesignSaveActions,
  DesignUnavailable,
} from './design-controls';
import { DesignUnitPaste } from './design-unit-paste';
import { UnitDraftEditor } from './unit-draft-editor';

function UnitTable({
  units,
  onEdit,
  uploadLink,
}: {
  units: readonly PlannedUnit[];
  onEdit?: (unit: PlannedUnit) => void;
  uploadLink?: (unit: PlannedUnit) => LinkOptions;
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
                {unit.whole_plot_label && <p>Whole plot: {unit.whole_plot_label}</p>}
                <p>Group: {unit.replicate_group || 'Not declared'}</p>
                <p>{humanizeCode(unit.replicate_kind)}</p>
              </td>
              <td className="px-3 py-3">{unit.placement || 'Not set'}</td>
              <td className="px-3 py-3">
                {unit.confirmation_status ? (
                  <p>{confirmationStatus[unit.confirmation_status]}</p>
                ) : (
                  !unit.current_run_id && 'Not bound'
                )}
                {unit.current_run_id ? (
                  <Link
                    className="text-primary underline underline-offset-4"
                    to="/runs/$id"
                    params={{ id: unit.current_run_id }}
                  >
                    View execution
                  </Link>
                ) : (
                  uploadLink &&
                  !unit.retired_at &&
                  (!unit.confirmation_status || unit.confirmation_status === 'awaiting_run') && (
                    <Link
                      {...uploadLink(unit)}
                      className="block text-primary underline underline-offset-4"
                      aria-label={`Upload a file into ${plannedUnitLabel(unit)}`}
                    >
                      Upload a file
                    </Link>
                  )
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
  uploadLink,
}: {
  experimentId: string;
  active: boolean;
  readOnlyReason: string | null;
  onAssignRuns?: () => void;
  uploadLink?: (unit: PlannedUnit) => LinkOptions;
}) {
  const [offset, setOffset] = useState(0),
    [includeRetired, setIncludeRetired] = useState(false);
  const query = useDesignUnits(experimentId, offset, includeRetired, active),
    count = useDesignUnits(experimentId, 0, false, active);
  const [drafts, setDrafts] = useState<UnitDraft[] | null>(null),
    [editing, setEditing] = useState(false);
  const onDenied = useCallback(() => {
    setDrafts(null);
    setEditing(false);
  }, []);
  const command = useStudyCommand<PlannedUnitPage, UnitBatch>({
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
  const editor = useDesignBatchEditor(command, setEditing);
  const denied = isAccessRefusal(query.error) || isAccessRefusal(count.error);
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
    editor.begin(snapshot.etag);
    setDrafts(rows);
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
    const outcome = await editor.save(prepareUnits(drafts));
    if (outcome) setDrafts(null);
    if (outcome === 'saved') {
      void query.refetch();
      void count.refetch();
    }
  }
  function close() {
    editor.close();
    if (!command.pending) setDrafts(null);
  }
  if (denied) {
    return (
      <DesignUnavailable
        onDenied={() => {
          onDenied();
          command.reset();
        }}
      />
    );
  }
  return (
    <section aria-label="Planned units" className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h3 className="text-sm font-medium">Planned units</h3>
        {activeCount !== undefined && (
          <p className="text-muted-foreground font-mono text-xs">
            {activeCount} / {UNIT_CAPACITY} active
          </p>
        )}
      </div>
      {activeCount !== undefined && activeCount > UNIT_CAPACITY && (
        <p role="status" className="text-warning text-sm">
          This historical experiment is over capacity. All units remain readable. Edit or retire
          existing units without increasing the active count.
        </p>
      )}
      {!readOnlyReason && onAssignRuns && <RunSetupButton experimentId={experimentId} />}
      {!readOnlyReason && onAssignRuns && (
        <Button type="button" variant="outline" size="sm" onClick={onAssignRuns}>
          Assign existing runs
        </Button>
      )}
      {readOnlyReason && <p className="text-muted-foreground text-sm">{readOnlyReason}</p>}
      {Boolean(query.error || count.error) && (
        <LoadError
          error={query.error ?? count.error}
          onRetry={() => {
            if (query.error) void query.refetch();
            if (count.error) void count.refetch();
          }}
        />
      )}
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
                    {snapshot.data.units.some((unit) => !unit.retired_at) && (
                      <Button
                        variant="outline"
                        size="sm"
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
                    )}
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
                uploadLink={uploadLink}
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
              Active capacity is {UNIT_CAPACITY} planned units.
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
                  <UnitDraftEditor
                    key={draft.key}
                    draft={draft}
                    index={index}
                    update={update}
                    onRemove={() =>
                      setDrafts(
                        (current) => current?.filter((row) => row.key !== draft.key) ?? null
                      )
                    }
                  />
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
              <ControlChangeReview review={command.controlReview} />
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
