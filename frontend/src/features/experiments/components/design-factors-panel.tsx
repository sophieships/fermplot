import { useCallback, useEffect, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import type { DesignCatalogUnit, Factor, FactorPage } from '@/lib/api/endpoints/experiment-design';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { isAccessRefusal } from '@/lib/api/errors';
import { humanizeCode } from '@/lib/status';
import { type FactorBatch } from '@/lib/validation/experiment-design.schema';
import { useDesignBatchEditor } from '../hooks/use-design-batch-editor';
import { useDesignCatalog, useDesignFactors } from '../hooks/use-design-pages';
import { useStudyCommand } from '../hooks/use-study-command';
import { type FactorDraft, factorDraft, prepareFactors } from '../lib/design-drafts';
import {
  DESIGN_PAGE_SIZE,
  FACTOR_CAPACITY,
  factorUnitLabel,
  hasKnownFactorKind,
} from '../lib/design-utils';
import { ControlChangeReview } from './control-change-review';
import {
  DesignCommandFeedback,
  DesignPageNav,
  DesignSaveActions,
  DesignUnavailable,
} from './design-controls';
import { FactorDraftEditor } from './factor-draft-editor';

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
              <td className="px-3 py-3">
                {hasKnownFactorKind(factor) ? humanizeCode(factor.kind) : 'Unknown factor type'}
              </td>
              <td className="max-w-72 px-3 py-3 break-words">
                {hasKnownFactorKind(factor) &&
                  (factor.kind === 'categorical'
                    ? factor.active_version.levels?.join(', ')
                    : factorUnitLabel(factor.active_version, units))}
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
                    disabled={Boolean(factor.retired_at) || !hasKnownFactorKind(factor)}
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
  const onDenied = useCallback(() => {
    setDrafts(null);
    setEditing(false);
  }, []);
  const command = useStudyCommand<FactorPage, FactorBatch>({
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
  const editor = useDesignBatchEditor(command, setEditing);
  const denied =
    isAccessRefusal(query.error) || isAccessRefusal(count.error) || isAccessRefusal(catalog.error);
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
  const activeFactors = snapshot?.data.factors.filter((factor) => !factor.retired_at) ?? [];
  const editableFactors = activeFactors.filter(hasKnownFactorKind);
  const unsupportedReviewedFactor = command.latest?.data.factors.some(
    (factor) =>
      !hasKnownFactorKind(factor) && drafts?.some((draft) => draft.original?.id === factor.id)
  );

  function begin(rows: FactorDraft[]) {
    if (!snapshot) return;
    editor.begin(snapshot.etag);
    setDrafts(rows);
  }
  function update(key: string, field: keyof FactorDraft, value: string | boolean) {
    setDrafts(
      (current) =>
        current?.map((row) => (row.key === key ? { ...row, [field]: value } : row)) ?? null
    );
  }
  async function save() {
    if (readOnlyReason || unsupportedReviewedFactor) return;
    if (!drafts) return;
    const outcome = await editor.save(prepareFactors(drafts));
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
    <section aria-label="Experiment factors" className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h3 className="text-sm font-medium">Factors</h3>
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
      {Boolean(query.error || count.error || catalog.error) && (
        <LoadError
          error={query.error ?? count.error ?? catalog.error}
          onRetry={() => {
            if (query.error) void query.refetch();
            if (count.error) void count.refetch();
            if (catalog.error) void catalog.refetch();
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
                    {activeFactors.length > 0 && (
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={!catalog.data || !editableFactors.length}
                        onClick={() => begin(editableFactors.map((factor) => factorDraft(factor)))}
                      >
                        Edit page
                      </Button>
                    )}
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
              Active factor capacity is {FACTOR_CAPACITY}.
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
                  <FactorDraftEditor
                    key={draft.key}
                    draft={draft}
                    index={index}
                    units={units}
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
              <DesignCommandFeedback
                command={command}
                canAccept={!readOnlyReason && !unsupportedReviewedFactor}
              >
                {command.latest && (
                  <FactorTable factors={command.latest.data.factors} units={units} />
                )}
              </DesignCommandFeedback>
              <ControlChangeReview review={command.controlReview} />
              <DesignSaveActions
                busy={command.busy}
                pending={Boolean(command.pending)}
                conflict={
                  command.conflict || Boolean(readOnlyReason) || Boolean(unsupportedReviewedFactor)
                }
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
