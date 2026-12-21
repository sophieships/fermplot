import { useCallback, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { useAnalysisChoices } from '@/hooks/use-analysis-choices';
import { useBalanceMethods } from '@/hooks/use-balance-methods';
import { useClosureSpecies } from '@/hooks/use-closure-species';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import type { BalanceMethodOption } from '@/lib/api/endpoints/balance-methods';
import type { DesignCatalogUnit } from '@/lib/api/endpoints/experiment-design';
import {
  experimentResponsesAPI,
  type ResponseBatch,
  type ResponseDefinition,
  type ResponsePage,
} from '@/lib/api/endpoints/experiment-responses';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { experimentEtag } from '@/lib/api/entity-tag';
import { isAccessRefusal } from '@/lib/api/errors';
import { countLabel } from '@/lib/count-label';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import type { EventSelector } from '@/lib/validation/experiment-responses.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useDesignCatalog } from '../hooks/use-design-pages';
import { useResponseDefinitions } from '../hooks/use-response-definitions';
import { useStudyCommand } from '../hooks/use-study-command';
import { type ClosureCatalog, closureEntryMetricIds } from '../lib/closure-drafts';
import { designReadOnlyReason } from '../lib/design-utils';
import {
  OBJECTIVE_LABELS,
  prepareResponses,
  RESPONSE_CAPACITY,
  RESPONSE_PAGE_SIZE,
  type ResponseDraft,
  responseDraft,
} from '../lib/response-drafts';
import { supportsResponseEditing } from '../lib/response-editability';
import type { MetricChoice } from '../lib/response-spec-drafts';
import {
  DesignCommandFeedback,
  DesignPageNav,
  DesignSaveActions,
  DesignUnavailable,
} from './design-controls';
import { ResponseDefinitionDetails } from './response-definition-details';
import { ResponseEditor } from './response-editor';
import { ResponseTemplateButtons } from './response-template-buttons';

function eventSummary(event: EventSelector): string {
  if (event.policy === 'unique_event_kind:v1') return `event ${event.event_kind}`;
  if (event.policy === 'explicit_per_run:v1')
    return `event bound in ${countLabel(event.bindings.length, 'run')}`;
  return 'unknown event selector';
}

function windowSummary(spec: ResponseDefinition['active_spec']['spec']): string {
  const window = spec.selection.window;
  switch (window.kind) {
    case 'all':
      return 'every observation';
    case 'interval':
      return `${window.start_hours}–${window.end_hours} h`;
    case 'phase':
      if (window.phase.policy === 'unique_phase_type:v1') return `phase ${window.phase.phase_type}`;
      if (window.phase.policy === 'explicit_per_run:v1')
        return `phase bound in ${countLabel(window.phase.bindings.length, 'run')}`;
      return 'unknown phase selector';
    case 'event':
      return eventSummary(window.event);
    case 'event_span':
      return `${eventSummary(window.start)} to ${eventSummary(window.end)}`;
    default:
      return 'unknown window';
  }
}

function objectiveSummary(row: ResponseDefinition): string {
  if (!Object.hasOwn(OBJECTIVE_LABELS, row.objective)) return 'Unknown objective';
  const label = OBJECTIVE_LABELS[row.objective];
  if (row.objective === 'target') return `${label} ${row.target_value}`;
  if (row.objective === 'within_range') return `${label} ${row.range_low} to ${row.range_high}`;
  return label;
}

function ResponseTable({
  experimentId,
  responses,
  metrics,
  units,
  balanceMethods,
  closureCatalog,
  onEdit,
}: {
  experimentId: string;
  responses: readonly ResponseDefinition[];
  metrics: readonly MetricChoice[];
  units: readonly DesignCatalogUnit[];
  balanceMethods: readonly BalanceMethodOption[];
  closureCatalog: ClosureCatalog;
  onEdit?: (response: ResponseDefinition) => void;
}) {
  const metricName = (id: string) => {
    const metric = metrics.find((row) => row.id === id);
    return metric
      ? `${metric.display_name}${metric.is_active === false ? ' (inactive)' : ''}`
      : 'Metric unavailable';
  };
  const unitLabel = (version: ResponseDefinition['active_spec']) =>
    'inputs' in version
      ? (version.output_basis ?? version.output_unit_symbol)
      : version.output_dimensionless
        ? 'dimensionless'
        : (units.find((unit) => unit.id === version.output_unit_id)?.symbol ?? 'unit unavailable');
  return (
    <div
      className="overflow-x-auto rounded-md border bg-card"
      role="region"
      aria-label="Response definitions"
      tabIndex={0}
    >
      <table className="w-full min-w-[720px] text-left text-sm">
        <caption className="sr-only">Response definitions with their active calculation</caption>
        <thead className="text-muted-foreground border-b text-xs">
          <tr>
            {[
              'Order',
              'Response',
              'Objective',
              'Calculation',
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
          {responses.map((row) => (
            <tr key={row.id}>
              <td className="px-3 py-3 font-mono tabular-nums">{row.position}</td>
              <th scope="row" className="max-w-64 px-3 py-3 font-medium break-words">
                {row.label}
                {row.is_primary && (
                  <span className="ml-2 rounded border px-1.5 text-xs font-normal">Primary</span>
                )}
              </th>
              <td className="px-3 py-3">{objectiveSummary(row)}</td>
              <td className="max-w-80 px-3 py-3 break-words">
                {Object.hasOwn(METHOD_LABELS, row.active_spec.method)
                  ? METHOD_LABELS[row.active_spec.method]
                  : 'Unknown method'}{' '}
                of{' '}
                {'inputs' in row.active_spec
                  ? row.active_spec.inputs.map((input) => metricName(input.metric_id)).join(', ')
                  : metricName(row.active_spec.metric_id)}
                , {windowSummary(row.active_spec.spec)}, in {unitLabel(row.active_spec)}
                <span className="text-muted-foreground ml-2 text-xs">
                  Version {row.active_spec.version}
                </span>
                <ResponseDefinitionDetails
                  experimentId={experimentId}
                  response={row}
                  units={units}
                  metricName={metricName}
                  closureCatalog={closureCatalog}
                />
              </td>
              <td className="px-3 py-3">{row.retired_at ? 'Retired' : 'Active'}</td>
              {onEdit && (
                <td className="px-3 py-3">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={
                      Boolean(row.retired_at) || !supportsResponseEditing(row, balanceMethods)
                    }
                    aria-label={`Edit response ${row.label}`}
                    onClick={() => onEdit(row)}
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
  const [draftEtag, setDraftEtag] = useState('');
  const onDenied = useCallback(() => {
    setDrafts(null);
    setEditing(false);
  }, []);
  const command = useStudyCommand<ResponsePage, ResponseBatch>({
    experimentId: experiment.id,
    subject: 'responses',
    write: (body, key, etag, signal) =>
      experimentResponsesAPI.save(experiment.id, body, key, etag, { signal }),
    readLatest: (signal) =>
      experimentResponsesAPI.list(
        experiment.id,
        { offset, limit: RESPONSE_PAGE_SIZE, include_retired: includeRetired },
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
  const catalogReady = Boolean(catalog.data && activeQuery.data && !activeQuery.error);
  const canAdd = activeCount !== undefined && activeCount < RESPONSE_CAPACITY && catalogReady;
  const editableRows = activeRows.filter((row) => supportsResponseEditing(row, balanceMethods));
  const locked = editing || Boolean(command.pending);
  function begin(rows: ResponseDraft[]) {
    if (!snapshot) return;
    command.reset();
    setDraftEtag(snapshot.etag);
    setDrafts(rows);
    setEditing(true);
  }
  async function save() {
    if (readOnlyReason || !drafts) return;
    const untouched = activeRows.filter(
      (row) => !drafts.some((draft) => draft.original?.id === row.id)
    );
    const prepared = prepareResponses(
      drafts,
      untouched,
      metricChoices,
      balanceMethods,
      closureCatalog
    );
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
      void activeQuery.refetch();
    }
  }
  function close() {
    command.close();
    setEditing(false);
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
                    disabled={!editableRows.length || !catalogReady}
                    onClick={() => begin(editableRows.map((row) => responseDraft(row)))}
                  >
                    Edit all active
                  </Button>
                  {authoring && (
                    <ResponseTemplateButtons
                      authoring={authoring}
                      disabled={!canAdd}
                      position={(activeRows.at(-1)?.position ?? 0) + 1}
                      onAdd={(draft) =>
                        begin([...editableRows.map((row) => responseDraft(row)), draft])
                      }
                    />
                  )}
                  <Button
                    size="sm"
                    disabled={!canAdd}
                    onClick={() =>
                      begin([
                        ...editableRows.map((row) => responseDraft(row)),
                        responseDraft(undefined, (activeRows.at(-1)?.position ?? 0) + 1),
                      ])
                    }
                  >
                    Add response
                  </Button>
                </>
              ))}
          </div>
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
                  readOnlyReason || command.pending || !catalogReady
                    ? undefined
                    : (row) => {
                        if (supportsResponseEditing(row, balanceMethods))
                          begin([responseDraft(row)]);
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
              <DesignCommandFeedback command={command} subject="responses">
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
