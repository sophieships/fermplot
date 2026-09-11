'use client';

import { isAccessRefusal } from '@/lib/api/errors';
import { humanizeCode } from '@/lib/status';
import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import type {
  Condition,
  ConditionKind,
  DesignCatalogUnit,
  Factor,
} from '@/lib/validation/experiment-design.schema';
import { ConditionEvidence } from './condition-evidence';
import { ConditionPaste } from './condition-paste';
import { ConditionDraftEditor } from './condition-draft-editor';
import { useDesignBatchEditor } from '../hooks/use-design-batch-editor';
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
import { DESIGN_PAGE_SIZE, designSelectClass, plannedUnitLabel } from '../lib/design-utils';
import {
  DesignCommandFeedback,
  DesignLoadError,
  DesignPageNav,
  DesignSaveActions,
  DesignUnavailable,
} from './design-controls';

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
    [editing, setEditing] = useState(false);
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
  const editor = useDesignBatchEditor(command, setEditing);
  const denied = [units.error, factors.error, matrix.error, catalog.error].some(isAccessRefusal),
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
    editor.begin(matrix.data.etag);
    setKind(nextKind);
    setDrafts(
      factors.data.data.factors
        .filter((factor) => !factor.retired_at)
        .map((factor) => conditionDraft(factor, nextKind, matrix.data!.data.assignments))
    );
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
    const outcome = await editor.save(prepareConditions(unitId, kind, drafts));
    if (outcome) setDrafts(null);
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
                      <ConditionDraftEditor
                        key={draft.factor.id}
                        draft={draft}
                        kind={kind}
                        units={catalog.data ?? []}
                        update={update}
                      />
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
                      editor.close();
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
