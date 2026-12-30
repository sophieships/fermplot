import { useCallback, useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useAnalysisChoices } from '@/hooks/use-analysis-choices';
import { useBalanceMethods } from '@/hooks/use-balance-methods';
import { useClosureSpecies } from '@/hooks/use-closure-species';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import {
  experimentResponsesAPI,
  type ResponseBatch,
  type ResponsePage,
} from '@/lib/api/endpoints/experiment-responses';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { experimentEtag } from '@/lib/api/entity-tag';
import { isAccessRefusal } from '@/lib/api/errors';
import { type ChangeReason, validateChangeReason } from '@/lib/change-reason';
import { useCurrentUser } from '@/providers/auth-provider';
import { useDesignCatalog } from '../hooks/use-design-pages';
import { useResponseDefinitions } from '../hooks/use-response-definitions';
import { useStudyCommand } from '../hooks/use-study-command';
import { closureEntryMetricIds } from '../lib/closure-drafts';
import { designReadOnlyReason } from '../lib/design-utils';
import {
  hasExistingResponseMutation,
  prepareResponses,
  RESPONSE_CAPACITY,
  RESPONSE_PAGE_SIZE,
  type ResponseDraft,
  responseContextChanges,
  responseDraft,
} from '../lib/response-drafts';
import { supportsResponseEditing } from '../lib/response-editability';
import {
  DesignCommandFeedback,
  DesignPageNav,
  DesignSaveActions,
  DesignUnavailable,
} from './design-controls';
import { ResponseEditor } from './response-editor';
import { ResponseTable } from './response-table';
import { ResponseTemplateButtons } from './response-template-buttons';

function ResponsesPanel({
  experiment,
  active,
  readOnlyReason,
}: {
  experiment: Experiment;
  active: boolean;
  readOnlyReason: string | null;
}) {
  const [offset, setOffset] = useState(0);
  const [includeRetired, setIncludeRetired] = useState(false);
  const query = useResponseDefinitions(experiment.id, offset, includeRetired, active);
  const activeQuery = useResponseDefinitions(experiment.id, 0, false, active);
  const catalog = useDesignCatalog(active);
  const choices = useAnalysisChoices(active && !readOnlyReason);
  const authoring = choices.data?.response_authoring;
  const balances = useBalanceMethods(active);
  const balanceMethods = balances.data?.methods ?? [];
  const [drafts, setDrafts] = useState<ResponseDraft[] | null>(null);
  const storedInputs = [
    ...(query.data?.data.responses ?? []),
    ...(activeQuery.data?.data.responses ?? []),
  ].flatMap(({ active_spec }) =>
    'inputs' in active_spec
      ? active_spec.inputs
      : [{ metric_id: active_spec.metric_id, input_key: '' }]
  );
  const draftEntryIds =
    drafts?.flatMap(
      ({ balance }) => balance?.closure?.entries.flatMap(closureEntryMetricIds) ?? []
    ) ?? [];
  const metrics = useSelectedMetrics(
    storedInputs
      .map(({ metric_id }) => metric_id)
      .concat(drafts?.map((row) => row.spec.metricId) ?? [], draftEntryIds),
    active
  );
  const metricChoices = metrics.data;
  const entryIds = new Set([
    ...draftEntryIds,
    ...storedInputs
      .filter(({ input_key }) => input_key.startsWith('species.'))
      .map(({ metric_id }) => metric_id),
  ]);
  const species = useClosureSpecies(
    metricChoices.flatMap(({ id, species }) => (entryIds.has(id) && species ? [species] : []))
  );
  const closureCatalog = {
    metrics: metricChoices,
    species: species.data,
    entryRoles: balances.data?.entry_roles ?? [],
  };
  const [editing, setEditing] = useState(false);
  const [editingExisting, setEditingExisting] = useState(false);
  const [draftEtag, setDraftEtag] = useState('');
  const [changeReason, setChangeReason] = useState<ChangeReason | null>(null);
  const [changeReasonNote, setChangeReasonNote] = useState('');
  const [changeReasonError, setChangeReasonError] = useState<string | null>(null);
  function onDenied() {
    setDrafts(null);
    setEditing(false);
    setEditingExisting(false);
    setChangeReason(null);
    setChangeReasonNote('');
    setChangeReasonError(null);
  }
  const command = useStudyCommand<ResponsePage, ResponseBatch>({
    experimentId: experiment.id,
    subject: 'responses',
    write: (body, key, etag, signal) =>
      experimentResponsesAPI.save(experiment.id, body, key, etag, { signal }),
    // Every active response fits one page, so a drafted response missing from it was retired.
    readLatest: (signal) =>
      experimentResponsesAPI.list(
        experiment.id,
        { offset: 0, limit: RESPONSE_PAGE_SIZE, include_retired: false },
        { signal }
      ),
    onDenied,
  });
  const reload = useCallback(() => {
    void query.refetch();
    void activeQuery.refetch();
    void catalog.refetch();
    void metrics.refetch();
  }, [activeQuery, catalog, metrics, query]);
  const denied = isAccessRefusal(query.error) || isAccessRefusal(activeQuery.error);
  const snapshot = query.data;
  const activeRows = activeQuery.data?.data.responses ?? [];
  const activeCount = activeQuery.data?.data.total;
  const refreshing = query.isFetching || activeQuery.isFetching;
  const coherent = snapshot?.etag === activeQuery.data?.etag;
  const editReady = Boolean(
    catalog.data && activeQuery.data && !activeQuery.error && coherent && !refreshing
  );
  const canAdd = activeCount !== undefined && activeCount < RESPONSE_CAPACITY && editReady;
  const editableRows = activeRows.filter((row) => supportsResponseEditing(row, balanceMethods));
  const locked = editing || Boolean(command.pending);
  const mutatesExisting =
    drafts !== null &&
    hasExistingResponseMutation(drafts, metricChoices, balanceMethods, closureCatalog);
  const showChangeReason = editingExisting || mutatesExisting;
  const contextChanges =
    drafts && command.latest ? responseContextChanges(drafts, command.latest.data.responses) : [];
  function begin(rows: ResponseDraft[], existing: boolean) {
    if (!activeQuery.data || !editReady) return;
    command.reset();
    setDraftEtag(activeQuery.data.etag);
    setDrafts(rows);
    setEditingExisting(existing);
    setChangeReason(null);
    setChangeReasonNote('');
    setChangeReasonError(null);
    setEditing(true);
  }
  async function save() {
    if (readOnlyReason || !drafts) return;
    if (command.pending) {
      const fresh = await command.submit(command.pending.body, draftEtag, []);
      if (fresh) {
        setEditing(false);
        setEditingExisting(false);
        setDrafts(null);
        void query.refetch();
        void activeQuery.refetch();
      }
      return;
    }
    const untouched = activeRows.filter(
      (row) => !drafts.some((draft) => draft.original?.id === row.id)
    );
    const reasonValue = { change_reason: changeReason, change_reason_note: changeReasonNote };
    const reasonRequired = hasExistingResponseMutation(
      drafts,
      metricChoices,
      balanceMethods,
      closureCatalog
    );
    const reasonIssue = validateChangeReason(reasonValue, { required: reasonRequired });
    if (reasonIssue) {
      setChangeReasonError(reasonIssue);
      return;
    }
    const prepared = prepareResponses(
      drafts,
      untouched,
      metricChoices,
      balanceMethods,
      closureCatalog,
      reasonValue
    );
    if (!prepared.ok) {
      command.localErrors(prepared.errors);
      return;
    }
    if (!prepared.body) {
      setEditing(false);
      setEditingExisting(false);
      setDrafts(null);
      return;
    }
    const fresh = await command.submit(prepared.body, draftEtag, prepared.labels);
    if (fresh) {
      setEditing(false);
      setEditingExisting(false);
      setDrafts(null);
      void query.refetch();
      void activeQuery.refetch();
    }
  }
  function close() {
    command.close();
    setEditing(false);
    if (!command.pending) {
      setEditingExisting(false);
      setDrafts(null);
    }
    if (command.conflict || command.latest) {
      void query.refetch();
      void activeQuery.refetch();
    }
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
    <section aria-label="Responses" className="min-w-0 space-y-4">
      <h2 className="text-base font-medium">Responses</h2>
      {readOnlyReason && <p className="text-muted-foreground text-sm">{readOnlyReason}</p>}
      {Boolean(query.error || activeQuery.error || catalog.error || metrics.error) && (
        <LoadError
          error={query.error ?? activeQuery.error ?? catalog.error ?? metrics.error}
          onRetry={reload}
        />
      )}
      {Boolean(balances.error) && (
        <LoadError error={balances.error} onRetry={() => void balances.refetch()} />
      )}
      {Boolean(choices.error) && (
        <LoadError error={choices.error} onRetry={() => void choices.refetch()} />
      )}
      {Boolean(species.error) && (
        <LoadError error={species.error} onRetry={() => void species.refetch()} />
      )}
      {!snapshot ? (
        !query.error && (
          <p role="status" className="text-muted-foreground text-sm">
            Loading responses…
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
              Include retired responses
            </label>
            <span className="flex-1" />
            {(!readOnlyReason || command.pending) &&
              !editing &&
              (command.pending ? (
                <Button size="sm" onClick={() => setEditing(true)}>
                  Recover saved response batch
                </Button>
              ) : (
                <>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={!editableRows.length || !editReady}
                    onClick={() =>
                      begin(
                        editableRows.map((row) => responseDraft(row)),
                        true
                      )
                    }
                  >
                    Edit all active
                  </Button>
                  {authoring && (
                    <ResponseTemplateButtons
                      authoring={authoring}
                      disabled={!canAdd}
                      position={(activeRows.at(-1)?.position ?? 0) + 1}
                      onAdd={(draft) =>
                        begin([...editableRows.map((row) => responseDraft(row)), draft], false)
                      }
                    />
                  )}
                  <Button
                    size="sm"
                    disabled={!canAdd}
                    onClick={() =>
                      begin(
                        [
                          ...editableRows.map((row) => responseDraft(row)),
                          responseDraft(undefined, (activeRows.at(-1)?.position ?? 0) + 1),
                        ],
                        false
                      )
                    }
                  >
                    Add response
                  </Button>
                </>
              ))}
          </div>
          {!readOnlyReason && !locked && !refreshing && activeQuery.data && !coherent && (
            <div role="status" className="text-sm">
              The experiment changed across these responses.{' '}
              <Button variant="outline" size="sm" onClick={reload}>
                Refresh responses
              </Button>
            </div>
          )}
          {!editing &&
            (snapshot.data.responses.length ? (
              <ResponseTable
                experimentId={experiment.id}
                responses={snapshot.data.responses}
                metrics={metricChoices}
                units={catalog.data ?? []}
                balanceMethods={balanceMethods}
                closureCatalog={closureCatalog}
                onEdit={
                  readOnlyReason || command.pending || !editReady
                    ? undefined
                    : (row) => {
                        if (supportsResponseEditing(row, balanceMethods))
                          begin([responseDraft(row)], true);
                      }
                }
              />
            ) : (
              <p className="text-muted-foreground rounded-md border p-6 text-sm">
                No {includeRetired ? '' : 'active '}responses defined.
              </p>
            ))}
          {!editing && (
            <DesignPageNav
              offset={offset}
              total={snapshot.data.total}
              disabled={locked}
              label="Response pages"
              onChange={setOffset}
            />
          )}
          {editing && drafts && (
            <form
              className="space-y-4"
              onSubmit={(event) => {
                event.preventDefault();
                void save();
              }}
            >
              <ResponseEditor
                experimentId={experiment.id}
                plannedUnitCount={
                  (command.latest?.etag ?? draftEtag) === experimentEtag(experiment)
                    ? experiment.planned_unit_count
                    : undefined
                }
                cohortHasGasSources={snapshot.data.cohort_has_gas_sources}
                drafts={drafts}
                metrics={metricChoices}
                units={catalog.data ?? []}
                authoring={authoring}
                disabled={command.busy || Boolean(command.pending) || Boolean(readOnlyReason)}
                onChange={(rows) => {
                  if (
                    command.roleDiagnostics.length &&
                    rows.some((row) => {
                      const previous = drafts.find(({ key }) => key === row.key)?.balance;
                      return (
                        row.balance?.closure !== previous?.closure ||
                        row.balance?.massClosure !== previous?.massClosure
                      );
                    })
                  )
                    command.clearRoleDiagnostics();
                  setDrafts(rows);
                }}
                onDenied={onDenied}
                onReload={reload}
                balanceMethods={balanceMethods}
                closureCatalog={closureCatalog}
                roleDiagnostics={command.roleDiagnostics}
              />
              {showChangeReason && (
                <ChangeReasonField
                  required={mutatesExisting}
                  reason={changeReason}
                  note={changeReasonNote}
                  error={changeReasonError}
                  disabled={command.busy || Boolean(command.pending) || Boolean(readOnlyReason)}
                  idPrefix="response-edit-change-reason"
                  onReasonChange={(next) => {
                    setChangeReason(next);
                    setChangeReasonError(null);
                  }}
                  onNoteChange={(next) => {
                    setChangeReasonNote(next);
                    setChangeReasonError(null);
                  }}
                />
              )}
              <DesignCommandFeedback
                command={command}
                subject="responses"
                canAccept={!readOnlyReason && contextChanges.length === 0}
              >
                {contextChanges.length > 0 && (
                  <Alert variant="error">
                    <AlertDescription>
                      <p>Cancel, then edit these responses again.</p>
                      <ul className="list-disc space-y-1 pl-5">
                        {contextChanges.map((change) => (
                          <li key={change}>{change}</li>
                        ))}
                      </ul>
                    </AlertDescription>
                  </Alert>
                )}
                {command.latest && (
                  <ResponseTable
                    experimentId={experiment.id}
                    responses={command.latest.data.responses}
                    metrics={metricChoices}
                    units={catalog.data ?? []}
                    balanceMethods={balanceMethods}
                    closureCatalog={closureCatalog}
                  />
                )}
              </DesignCommandFeedback>
              <DesignSaveActions
                busy={command.busy}
                pending={Boolean(command.pending)}
                conflict={command.conflict}
                onCancel={close}
              />
            </form>
          )}
          {!editing && <DesignCommandFeedback command={command} subject="responses" />}
        </>
      )}
    </section>
  );
}

export function ExperimentResponses({
  experiment,
  active,
}: {
  experiment: Experiment;
  active: boolean;
}) {
  const { scopeKey, principal } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  const role = principal?.active_workspace?.role;
  const readOnlyReason =
    designReadOnlyReason(experiment, role) ??
    (capabilities.can('responses.write') ? null : capabilities.writeUnavailableReason);
  return (
    <ResponsesPanel
      key={`${scopeKey}:${role}:${experiment.id}:${capabilities.retains('responses.write')}`}
      experiment={experiment}
      active={active}
      readOnlyReason={readOnlyReason}
    />
  );
}
