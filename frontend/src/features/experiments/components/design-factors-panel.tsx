'use client';

import { humanizeCode } from '@/lib/status';
import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import type {
  DesignCatalogUnit,
  Factor,
  FactorPage,
} from '@/lib/validation/experiment-design.schema';
import { useStudyCommand } from '../hooks/use-study-command';
import { useDesignCatalog, useDesignFactors } from '../hooks/use-design-pages';
import { factorDraft, prepareFactors, type FactorDraft } from '../lib/design-drafts';
import {
  DESIGN_PAGE_SIZE,
  FACTOR_CAPACITY,
  designSelectClass,
  designTextareaClass,
  factorUnitLabel,
} from '../lib/design-utils';
import { isExperimentAccessError } from '../lib/experiment-utils';
import {
  DesignCommandFeedback,
  DesignLoadError,
  DesignPageNav,
  DesignSaveActions,
  DesignUnavailable,
} from './design-controls';

function FactorTable({
  factors,
  units,
  onEdit,
}: {
  factors: readonly Factor[];
  units: readonly DesignCatalogUnit[];
  onEdit?: (factor: Factor) => void;
}) {
  return (
    <div
      className="overflow-x-auto rounded-md border bg-card"
      role="region"
      aria-label="Factor definitions"
      tabIndex={0}
    >
      <table className="w-full min-w-[620px] text-left text-sm">
        <caption className="sr-only">Factor definitions and retirement state</caption>
        <thead className="text-muted-foreground border-b text-xs">
          <tr>
            {['Order', 'Factor', 'Type', 'Definition', 'State', ...(onEdit ? ['Actions'] : [])].map(
              (label) => (
                <th key={label} scope="col" className="px-3 py-2 font-medium">
                  {label}
                </th>
              )
            )}
          </tr>
        </thead>
        <tbody className="divide-y">
          {factors.map((factor) => (
            <tr key={factor.id}>
              <td className="px-3 py-3 font-mono tabular-nums">{factor.position}</td>
              <th scope="row" className="max-w-64 px-3 py-3 font-medium break-words">
                {factor.name}
              </th>
              <td className="px-3 py-3">{humanizeCode(factor.kind)}</td>
              <td className="max-w-72 px-3 py-3 break-words">
                {factor.kind === 'categorical'
                  ? factor.active_version.levels?.join(', ')
                  : factorUnitLabel(factor.active_version, units)}
                <span className="text-muted-foreground ml-2 text-xs">
                  Version {factor.active_version.version}
                </span>
              </td>
              <td className="px-3 py-3">{factor.retired_at ? 'Retired' : 'Active'}</td>
              {onEdit && (
                <td className="px-3 py-3">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={Boolean(factor.retired_at)}
                    aria-label={`Edit factor ${factor.name}`}
                    onClick={() => onEdit(factor)}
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
export function DesignFactorsPanel({
  experimentId,
  active,
  readOnlyReason,
}: {
  experimentId: string;
  active: boolean;
  readOnlyReason: string | null;
}) {
  const [offset, setOffset] = useState(0),
    [includeRetired, setIncludeRetired] = useState(false);
  const query = useDesignFactors(experimentId, offset, includeRetired, active);
  const count = useDesignFactors(experimentId, 0, false, active);
  const catalog = useDesignCatalog(active);
  const [drafts, setDrafts] = useState<FactorDraft[] | null>(null);
  const [editing, setEditing] = useState(false);
  const [draftEtag, setDraftEtag] = useState('');
  const onDenied = useCallback(() => {
    setDrafts(null);
    setEditing(false);
  }, []);
  const command = useStudyCommand<FactorPage>({
    experimentId,
    write: (body, key, etag, signal) =>
      experimentDesignAPI.save(experimentId, 'factors', body, key, etag, { signal }),
    readLatest: (signal) =>
      experimentDesignAPI.factors(
        experimentId,
        { offset, limit: DESIGN_PAGE_SIZE, include_retired: includeRetired },
        { signal }
      ),
    onDenied,
  });
  const denied =
    isExperimentAccessError(query.error) ||
    isExperimentAccessError(count.error) ||
    isExperimentAccessError(catalog.error);
  const reset = command.reset;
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
    units = catalog.data ?? [];
  const locked = editing || Boolean(command.pending);
  const activeCount = count.data?.data.total;
  const atCapacity = activeCount === undefined || activeCount >= FACTOR_CAPACITY;
  function begin(rows: FactorDraft[]) {
    if (!snapshot) return;
    command.reset();
    setDraftEtag(snapshot.etag);
    setDrafts(rows);
    setEditing(true);
  }
  function update(key: string, field: keyof FactorDraft, value: string | boolean) {
    setDrafts(
      (current) =>
        current?.map((row) => (row.key === key ? { ...row, [field]: value } : row)) ?? null
    );
  }
  async function save() {
    if (readOnlyReason) return;
    if (!drafts) return;
    const prepared = prepareFactors(drafts);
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
    <section aria-label="Study factors" className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-medium">Factors</h3>
          <p className="text-muted-foreground mt-1 text-xs">
            Define what varies between planned units. Existing values keep the definition version
            they were recorded against.
          </p>
        </div>
        {activeCount !== undefined && (
          <p className="text-muted-foreground font-mono text-xs">
            {activeCount} / {FACTOR_CAPACITY} active
          </p>
        )}
      </div>
      {activeCount !== undefined && activeCount > FACTOR_CAPACITY && (
        <p role="status" className="text-warning text-sm">
          This historical design is over capacity. Existing factors remain readable and editable;
          retire factors before increasing the active count.
        </p>
      )}
      {readOnlyReason && <p className="text-muted-foreground text-sm">{readOnlyReason}</p>}
      {Boolean(query.error || catalog.error) && (
        <DesignLoadError
          retry={() => {
            void query.refetch();
            void catalog.refetch();
          }}
        />
      )}
      {!snapshot ? (
        !query.error && (
          <p role="status" className="text-muted-foreground text-sm">
            Loading factors…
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
              Include retired factors
            </label>
            <span className="flex-1" />
            {(!readOnlyReason || command.pending) && !editing && (
              <>
                {command.pending ? (
                  <Button size="sm" onClick={() => setEditing(true)}>
                    Recover saved factor batch
                  </Button>
                ) : (
                  <>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={
                        !snapshot.data.factors.some((factor) => !factor.retired_at) || !catalog.data
                      }
                      onClick={() =>
                        begin(
                          snapshot.data.factors
                            .filter((factor) => !factor.retired_at)
                            .map((factor) => factorDraft(factor))
                        )
                      }
                    >
                      Edit page
                    </Button>
                    <Button
                      size="sm"
                      disabled={atCapacity || !catalog.data}
                      onClick={() =>
                        begin([
                          factorDraft(undefined, (snapshot.data.factors.at(-1)?.position ?? 0) + 1),
                        ])
                      }
                    >
                      Add factor
                    </Button>
                  </>
                )}
              </>
            )}
          </div>
          {!editing &&
            (snapshot.data.factors.length ? (
              <FactorTable
                factors={snapshot.data.factors}
                units={units}
                onEdit={
                  readOnlyReason || command.pending || !catalog.data
                    ? undefined
                    : (factor) => begin([factorDraft(factor)])
                }
              />
            ) : (
              <p className="text-muted-foreground rounded-md border p-6 text-sm">
                No {includeRetired ? '' : 'active '}factors defined.
              </p>
            ))}
          {atCapacity && !readOnlyReason && !command.pending && (
            <p className="text-muted-foreground text-xs">
              Active factor capacity is {FACTOR_CAPACITY}. You can edit or retire existing factors.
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
                      {draft.original?.name || `New factor ${index + 1}`}
                      {draft.retire ? ' — will retire' : ''}
                    </legend>
                    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                      <div className="space-y-1">
                        <Label htmlFor={`factor-name-${draft.key}`}>Name</Label>
                        <Input
                          id={`factor-name-${draft.key}`}
                          required
                          maxLength={120}
                          disabled={draft.retire}
                          value={draft.name}
                          onChange={(event) => update(draft.key, 'name', event.target.value)}
                        />
                      </div>
                      <div className="space-y-1">
                        <Label htmlFor={`factor-kind-${draft.key}`}>Type</Label>
                        <select
                          id={`factor-kind-${draft.key}`}
                          required
                          disabled={draft.retire || Boolean(draft.original)}
                          className={designSelectClass}
                          value={draft.kind}
                          onChange={(event) => update(draft.key, 'kind', event.target.value)}
                        >
                          <option value="" disabled>
                            Choose a type
                          </option>
                          <option value="numeric">Numeric</option>
                          <option value="categorical">Categorical</option>
                        </select>
                      </div>
                      <div className="space-y-1">
                        <Label htmlFor={`factor-order-${draft.key}`}>Order</Label>
                        <Input
                          id={`factor-order-${draft.key}`}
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
                      {draft.kind === 'numeric' && (
                        <div className="space-y-1 sm:col-span-2">
                          <Label htmlFor={`factor-unit-${draft.key}`}>
                            Canonical unit or dimensionless
                          </Label>
                          <select
                            id={`factor-unit-${draft.key}`}
                            required
                            disabled={draft.retire}
                            value={draft.unitChoice}
                            onChange={(event) =>
                              update(draft.key, 'unitChoice', event.target.value)
                            }
                            className={designSelectClass}
                          >
                            <option value="" disabled>
                              Choose explicitly
                            </option>
                            <option value="dimensionless">Dimensionless</option>
                            {units
                              .filter((unit) => unit.base_unit_id === null)
                              .map((unit) => (
                                <option key={unit.id} value={unit.id}>
                                  {unit.symbol} — {unit.name}
                                </option>
                              ))}
                          </select>
                        </div>
                      )}
                      {draft.kind === 'categorical' && (
                        <div className="space-y-1 sm:col-span-2">
                          <Label htmlFor={`factor-levels-${draft.key}`}>
                            Approved levels, one per line
                          </Label>
                          <textarea
                            id={`factor-levels-${draft.key}`}
                            className={designTextareaClass}
                            required
                            disabled={draft.retire}
                            value={draft.levels}
                            onChange={(event) => update(draft.key, 'levels', event.target.value)}
                          />
                          <p className="text-muted-foreground text-xs">
                            Case-sensitive; up to 100 unique levels, 120 characters each.
                          </p>
                        </div>
                      )}
                    </div>
                    <div className="mt-3 flex flex-wrap gap-2">
                      {draft.original ? (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => update(draft.key, 'retire', !draft.retire)}
                        >
                          {draft.retire ? 'Undo retirement' : 'Retire factor'}
                        </Button>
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
                          Remove new factor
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
                    drafts.length >= 20 ||
                    (activeCount ?? 20) +
                      drafts.filter((row) => !row.original).length -
                      drafts.filter((row) => row.retire).length >=
                      FACTOR_CAPACITY
                  }
                  onClick={() =>
                    setDrafts((current) => [
                      ...(current ?? []),
                      factorDraft(
                        undefined,
                        Number(current?.at(-1)?.position ?? activeCount ?? 0) + 1
                      ),
                    ])
                  }
                >
                  Add another factor
                </Button>
              </fieldset>
              <DesignCommandFeedback command={command} canAccept={!readOnlyReason}>
                {command.latest && (
                  <FactorTable factors={command.latest.data.factors} units={units} />
                )}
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
            label="Factor pages"
            onChange={setOffset}
          />
        </>
      )}
    </section>
  );
}
