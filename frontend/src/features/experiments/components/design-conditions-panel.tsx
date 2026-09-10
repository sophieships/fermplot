'use client';

import { humanizeCode } from '@/lib/status';
import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import type {
  Condition,
  ConditionKind,
  DesignCatalogUnit,
  Factor,
} from '@/lib/validation/experiment-design.schema';
import { useStudyCommand } from '../hooks/use-study-command';
import {
  readConditionMatrix,
  useConditionMatrix,
  useDesignCatalog,
  useDesignFactors,
  useDesignUnits,
  type ConditionMatrix,
} from '../hooks/use-design-pages';
import { conditionDraft, prepareConditions, type ConditionDraft } from '../lib/design-drafts';
import {
  DESIGN_PAGE_SIZE,
  designSelectClass,
  designTextareaClass,
  factorUnitLabel,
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

function ConditionEvidence({
  assignment,
  factor,
  units,
}: {
  assignment?: Condition;
  factor: Factor;
  units: readonly DesignCatalogUnit[];
}) {
  if (!assignment) return <span className="text-muted-foreground">Missing</span>;
  return (
    <div className="space-y-1">
      <p className="font-mono">
        {assignment.value_numeric ?? assignment.value_categorical}{' '}
        {assignment.value_numeric !== null && factorUnitLabel(assignment.factor_version, units)}
      </p>
      <p className="text-muted-foreground text-xs">
        Definition v{assignment.factor_version.version}
        {assignment.factor_version.id !== factor.active_version.id
          ? ' · Earlier definition retained'
          : ''}
      </p>
      {assignment.provenance && (
        <p className="text-xs whitespace-pre-wrap break-words">
          Provenance: {assignment.provenance}
        </p>
      )}
      <details className="text-xs">
        <summary className="cursor-pointer">Recorded evidence</summary>
        <p>
          {assignment.actor} · {assignment.created_at}
        </p>
        {assignment.reason && <p>Reason: {assignment.reason}</p>}
        <p>Factor: {assignment.factor_version.name}</p>
        {assignment.factor_version.levels && (
          <p>Levels: {assignment.factor_version.levels.join(', ')}</p>
        )}
      </details>
    </div>
  );
}
function ConditionTable({
  assignments,
  factors,
  units,
}: {
  assignments: readonly Condition[];
  factors: readonly Factor[];
  units: readonly DesignCatalogUnit[];
}) {
  return (
    <div
      className="overflow-x-auto rounded-md border"
      role="region"
      tabIndex={0}
      aria-label="Condition comparison table"
    >
      <table className="w-full min-w-[540px] text-left text-sm">
        <caption className="sr-only">Planned and recorded conditions remain separate</caption>
        <thead className="border-b text-xs text-muted-foreground">
          <tr>
            {['Factor', 'Planned condition', 'Recorded condition'].map((label) => (
              <th scope="col" key={label} className="p-3 font-medium">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y">
          {factors.map((factor) => (
            <tr key={factor.id}>
              <th scope="row" className="max-w-48 p-3 align-top font-medium break-words">
                {factor.name}
                {factor.retired_at && (
                  <p className="text-muted-foreground text-xs">Retired factor</p>
                )}
              </th>
              {(['planned', 'recorded'] as const).map((kind) => (
                <td className="max-w-72 p-3 align-top" key={kind}>
                  <ConditionEvidence
                    assignment={assignments.find(
                      (value) => value.factor_id === factor.id && value.kind === kind
                    )}
                    factor={factor}
                    units={units}
                  />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
function ConditionPaste({
  unitId,
  drafts,
  kind,
  disabled,
  onApply,
}: {
  unitId: string;
  drafts: ConditionDraft[];
  kind: ConditionKind;
  disabled: boolean;
  onApply: (drafts: ConditionDraft[]) => void;
}) {
  const [text, setText] = useState(''),
    [preview, setPreview] = useState<ConditionDraft[] | null>(null),
    [errors, setErrors] = useState<string[]>([]);
  function inspect() {
    const rows = text.trimEnd().split(/\r?\n/),
      failures: string[] = [],
      seen = new Set<string>();
    if (!text.trim() || rows.length > drafts.length) {
      setErrors(['Paste one row per visible factor, within the current page.']);
      return;
    }
    const next = drafts.map((draft) => ({ ...draft }));
    rows.forEach((row, index) => {
      const [name, value = '', provenance = '', reason = '', ...extra] = row.split('\t');
      const match = next.find((draft) => draft.factor.name === name?.trim());
      if (!match || seen.has(name.trim()) || extra.length) {
        failures.push(
          `Row ${index + 1}: use a distinct visible factor name and no more than four columns.`
        );
        return;
      }
      seen.add(name.trim());
      match.value = value.trim();
      match.provenance = provenance.trim();
      match.reason = reason.trim();
    });
    const prepared = prepareConditions(unitId, kind, next);
    if (!prepared.ok) failures.push(...prepared.errors);
    setErrors(failures);
    setPreview(failures.length ? null : next);
  }
  return (
    <details className="rounded-md border p-3">
      <summary className="text-primary cursor-pointer text-sm">
        Paste {kind} conditions for this unit
      </summary>
      <div className="mt-3 space-y-3">
        <p className="text-muted-foreground text-xs">
          Tab-separated columns without a header: exact visible factor name, value, provenance,
          correction reason. Leave provenance and reason empty for planned values. An empty value
          clears an existing assignment; missing factors keep their draft values.
        </p>
        <textarea
          aria-label={`Tab-separated ${kind} conditions`}
          className={designTextareaClass}
          value={text}
          disabled={disabled}
          maxLength={4 * 1024 * 1024}
          onChange={(event) => {
            setText(event.target.value);
            setPreview(null);
            setErrors([]);
          }}
        />
        <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={inspect}>
          Preview pasted conditions
        </Button>
        {errors.length > 0 && (
          <ul role="alert" className="text-error list-disc pl-5 text-sm">
            {errors.map((message, index) => (
              <li key={index}>{message}</li>
            ))}
          </ul>
        )}
        {preview && (
          <>
            <ul className="space-y-1 text-sm">
              {preview.map((draft) => (
                <li key={draft.factor.id}>
                  {draft.factor.name}:{' '}
                  <span className="font-mono">
                    {draft.value || (draft.original ? 'Clear assignment' : 'Missing')}
                  </span>
                  {kind === 'recorded' && draft.value && <> · Provenance: {draft.provenance}</>}
                  {draft.reason && <> · Reason: {draft.reason}</>}
                </li>
              ))}
            </ul>
            <Button
              type="button"
              size="sm"
              disabled={disabled}
              onClick={() => {
                onApply(preview);
                setPreview(null);
                setText('');
              }}
            >
              Apply preview to draft
            </Button>
          </>
        )}
      </div>
    </details>
  );
}
export function DesignConditionsPanel({
  experimentId,
  active,
  readOnlyReason,
}: {
  experimentId: string;
  active: boolean;
  readOnlyReason: string | null;
}) {
  const [unitOffset, setUnitOffset] = useState(0),
    [factorOffset, setFactorOffset] = useState(0),
    [includeRetired, setIncludeRetired] = useState(false),
    [unitId, setUnitId] = useState<string | null>(null);
  const units = useDesignUnits(experimentId, unitOffset, includeRetired, active),
    factors = useDesignFactors(experimentId, factorOffset, includeRetired, active),
    catalog = useDesignCatalog(active);
  const matrix = useConditionMatrix(experimentId, unitId, factors.data, active);
  const [drafts, setDrafts] = useState<ConditionDraft[] | null>(null),
    [kind, setKind] = useState<ConditionKind>('planned'),
    [editing, setEditing] = useState(false),
    [draftEtag, setDraftEtag] = useState('');
  const onDenied = useCallback(() => {
    setDrafts(null);
    setEditing(false);
    setUnitId(null);
  }, []);
  const command = useStudyCommand<ConditionMatrix>({
    experimentId,
    write: (body, key, etag, signal) =>
      experimentDesignAPI.save(experimentId, 'conditions', body, key, etag, { signal }),
    readLatest: async (signal) => {
      const freshFactors = await experimentDesignAPI.factors(
        experimentId,
        { offset: factorOffset, limit: DESIGN_PAGE_SIZE, include_retired: includeRetired },
        { signal }
      );
      return readConditionMatrix(experimentId, unitId!, freshFactors, signal);
    },
    onDenied,
  });
  const denied = [units.error, factors.error, matrix.error, catalog.error].some(
      isExperimentAccessError
    ),
    reset = command.reset;
  useEffect(() => {
    if (denied) {
      onDenied();
      reset();
    }
  }, [denied, onDenied, reset]);
  const unit = units.data?.data.units.find((item) => item.id === unitId),
    locked = editing || Boolean(command.pending),
    readOnly =
      readOnlyReason ||
      (unit?.retired_at
        ? 'Retired units retain their condition evidence and cannot be edited.'
        : null);
  const coherent =
    units.data?.etag === matrix.data?.etag && factors.data?.etag === matrix.data?.etag;
  function begin(nextKind: ConditionKind) {
    if (!matrix.data || !factors.data || !coherent) return;
    command.reset();
    setKind(nextKind);
    setDrafts(
      factors.data.data.factors
        .filter((factor) => !factor.retired_at)
        .map((factor) => conditionDraft(factor, nextKind, matrix.data!.data.assignments))
    );
    setDraftEtag(matrix.data.etag);
    setEditing(true);
  }
  function update(
    id: string,
    field: 'value' | 'provenance' | 'reason' | 'useCurrentDefinition',
    value: string | boolean
  ) {
    setDrafts(
      (current) =>
        current?.map((draft) => (draft.factor.id === id ? { ...draft, [field]: value } : draft)) ??
        null
    );
  }
  async function save() {
    if (readOnly) return;
    if (!drafts || !unitId) return;
    const prepared = prepareConditions(unitId, kind, drafts);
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
    }
  }
  function refresh() {
    void catalog.refetch();
    void units.refetch();
    void factors.refetch();
    void matrix.refetch();
  }
  if (denied) return <DesignUnavailable />;
  return (
    <section aria-label="Conditions" className="min-w-0 space-y-4">
      <div>
        <h3 className="text-sm font-medium">Planned and recorded conditions</h3>
        <p className="text-muted-foreground mt-1 max-w-prose text-xs">
          Choose a planned unit to view and edit its planned and recorded conditions.
        </p>
      </div>
      {readOnly && <p className="text-muted-foreground text-sm">{readOnly}</p>}
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={includeRetired}
          disabled={locked}
          onChange={(event) => {
            setIncludeRetired(event.target.checked);
            setUnitId(null);
            setUnitOffset(0);
            setFactorOffset(0);
          }}
        />
        Include retired units and factors
      </label>
      {Boolean(units.error || factors.error || catalog.error) && (
        <DesignLoadError retry={refresh} />
      )}
      {units.data && (
        <>
          <div className="max-w-lg space-y-1">
            <Label htmlFor="condition-unit">Planned unit</Label>
            <select
              id="condition-unit"
              className={designSelectClass}
              value={unitId ?? ''}
              disabled={locked}
              onChange={(event) => setUnitId(event.target.value || null)}
            >
              <option value="">Choose a unit</option>
              {units.data.data.units.map((item) => (
                <option key={item.id} value={item.id}>
                  {plannedUnitLabel(item)}
                  {item.retired_at ? ' (retired)' : ''}
                </option>
              ))}
            </select>
            <p className="text-muted-foreground text-xs">
              {units.data.data.total} units.
              {units.data.data.total > DESIGN_PAGE_SIZE && ' Page through all units below.'}
            </p>
          </div>
          <DesignPageNav
            offset={unitOffset}
            total={units.data.data.total}
            label="Condition unit pages"
            disabled={locked}
            onChange={(offset) => {
              setUnitOffset(offset);
              setUnitId(null);
            }}
          />
        </>
      )}
      {unitId && (
        <>
          {Boolean(matrix.error) && <DesignLoadError retry={refresh} />}
          {matrix.isPending && !matrix.error && (
            <p role="status" className="text-muted-foreground text-sm">
              Loading condition evidence…
            </p>
          )}
          {matrix.data && factors.data && (
            <>
              {!coherent && (
                <div role="status" className="text-sm">
                  The study changed across these pages.{' '}
                  <Button variant="outline" size="sm" onClick={refresh}>
                    Refresh condition context
                  </Button>
                </div>
              )}
              {!editing && (
                <>
                  {factors.data.data.factors.length ? (
                    <ConditionTable
                      assignments={matrix.data.data.assignments}
                      factors={factors.data.data.factors}
                      units={catalog.data ?? []}
                    />
                  ) : (
                    <p className="text-muted-foreground text-sm">No factors are defined.</p>
                  )}
                  <div className="flex flex-wrap gap-2">
                    {command.pending ? (
                      <Button size="sm" onClick={() => setEditing(true)}>
                        Recover saved condition batch
                      </Button>
                    ) : (
                      !readOnly &&
                      factors.data.data.factors.some((factor) => !factor.retired_at) && (
                        <>
                          {(['planned', 'recorded'] as const).map((value) => (
                            <Button
                              key={value}
                              variant="outline"
                              size="sm"
                              disabled={!coherent || Boolean(matrix.error)}
                              onClick={() => begin(value)}
                            >
                              Edit {value} conditions
                            </Button>
                          ))}
                        </>
                      )
                    )}
                  </div>
                </>
              )}
              {editing && drafts && (
                <form
                  className="space-y-4"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void save();
                  }}
                >
                  <h4 className="text-sm font-medium">
                    {humanizeCode(kind)} conditions ·{' '}
                    {unit ? plannedUnitLabel(unit) : 'Selected unit'}
                  </h4>
                  <fieldset
                    disabled={command.busy || Boolean(command.pending) || Boolean(readOnly)}
                    className="space-y-4"
                  >
                    {drafts.map((draft) => (
                      <fieldset
                        key={draft.factor.id}
                        className="space-y-3 rounded-md border bg-card p-4"
                      >
                        <legend className="px-1 text-sm font-medium">{draft.factor.name}</legend>
                        {draft.original && (
                          <ConditionEvidence
                            assignment={draft.original}
                            factor={draft.factor}
                            units={catalog.data ?? []}
                          />
                        )}
                        <div className="space-y-1">
                          <Label htmlFor={`condition-value-${draft.factor.id}`}>
                            {humanizeCode(kind)} value ·{' '}
                            {factorUnitLabel(draft.factor.active_version, catalog.data ?? [])}
                          </Label>
                          {draft.factor.kind === 'numeric' ? (
                            <Input
                              id={`condition-value-${draft.factor.id}`}
                              inputMode="decimal"
                              value={draft.value}
                              maxLength={80}
                              onChange={(event) =>
                                update(draft.factor.id, 'value', event.target.value)
                              }
                              className="font-mono"
                              placeholder="Missing"
                            />
                          ) : (
                            <select
                              id={`condition-value-${draft.factor.id}`}
                              value={draft.value}
                              className={designSelectClass}
                              onChange={(event) =>
                                update(draft.factor.id, 'value', event.target.value)
                              }
                            >
                              <option value="">Missing / clear existing value</option>
                              {draft.original?.value_categorical &&
                                !draft.factor.active_version.levels?.includes(
                                  draft.original.value_categorical
                                ) && (
                                  <option value={draft.original.value_categorical}>
                                    {draft.original.value_categorical} (earlier definition)
                                  </option>
                                )}
                              {draft.factor.active_version.levels?.map((level) => (
                                <option value={level} key={level}>
                                  {level}
                                </option>
                              ))}
                            </select>
                          )}
                          <p className="text-muted-foreground text-xs">
                            Leaving an existing value empty clears it on Save. Changes use current
                            definition v{draft.factor.active_version.version}.
                          </p>
                        </div>
                        {draft.original &&
                          draft.original.factor_version.id !== draft.factor.active_version.id && (
                            <label className="flex items-start gap-2 text-sm">
                              <input
                                type="checkbox"
                                checked={draft.useCurrentDefinition}
                                onChange={(event) =>
                                  update(
                                    draft.factor.id,
                                    'useCurrentDefinition',
                                    event.target.checked
                                  )
                                }
                              />
                              Explicitly reapply this value to the current definition
                            </label>
                          )}
                        {kind === 'recorded' && (
                          <>
                            <div className="space-y-1">
                              <Label htmlFor={`condition-provenance-${draft.factor.id}`}>
                                Provenance (required for a value)
                              </Label>
                              <textarea
                                id={`condition-provenance-${draft.factor.id}`}
                                className={designTextareaClass}
                                maxLength={2000}
                                value={draft.provenance}
                                onChange={(event) =>
                                  update(draft.factor.id, 'provenance', event.target.value)
                                }
                              />
                            </div>
                            {draft.original && (
                              <div className="space-y-1">
                                <Label htmlFor={`condition-reason-${draft.factor.id}`}>
                                  Correction reason (required to change or clear)
                                </Label>
                                <textarea
                                  id={`condition-reason-${draft.factor.id}`}
                                  className={designTextareaClass}
                                  maxLength={2000}
                                  value={draft.reason}
                                  onChange={(event) =>
                                    update(draft.factor.id, 'reason', event.target.value)
                                  }
                                />
                              </div>
                            )}
                          </>
                        )}
                      </fieldset>
                    ))}
                    <ConditionPaste
                      unitId={unitId}
                      drafts={drafts}
                      kind={kind}
                      disabled={command.busy || Boolean(command.pending)}
                      onApply={setDrafts}
                    />
                  </fieldset>
                  <DesignCommandFeedback command={command} canAccept={!readOnly}>
                    {command.latest && (
                      <ConditionTable
                        assignments={command.latest.data.assignments}
                        factors={factors.data.data.factors}
                        units={catalog.data ?? []}
                      />
                    )}
                  </DesignCommandFeedback>
                  <DesignSaveActions
                    busy={command.busy}
                    pending={Boolean(command.pending)}
                    conflict={command.conflict || Boolean(readOnly)}
                    onCancel={() => {
                      command.close();
                      setEditing(false);
                      if (!command.pending) setDrafts(null);
                    }}
                  />
                </form>
              )}
              {!editing && <DesignCommandFeedback command={command} />}
              <DesignPageNav
                offset={factorOffset}
                total={factors.data.data.total}
                label="Condition factor pages"
                disabled={locked}
                onChange={setFactorOffset}
              />
            </>
          )}
        </>
      )}
    </section>
  );
}
