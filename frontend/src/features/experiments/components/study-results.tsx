import { useCallback, useMemo, useState } from 'react';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import {
  canSaveResultsSelection,
  resultsEvidenceDraft,
} from '@/features/artifacts/lib/save-evidence';
import { SaveEvidenceDialog } from '@/features/boards/components/save-evidence-dialog';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { experimentEtag } from '@/lib/api/entity-tag';
import { isAccessRefusal } from '@/lib/api/errors';
import { countLabel } from '@/lib/count-label';
import { dynamic } from '@/lib/dynamic';
import type { ConditionKind } from '@/lib/validation/experiment-design.schema';
import { MATRIX_PAGE_SIZE, type MatrixSort } from '@/lib/validation/prepared-study.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useDesignCatalog, useDesignFactors } from '../hooks/use-design-pages';
import { useResponseDefinitions } from '../hooks/use-response-definitions';
import { type JobCommand, useResponseJobCommand } from '../hooks/use-response-jobs';
import { useResponseRefresh } from '../hooks/use-response-refresh';
import {
  emptyMatrixSelection,
  type MatrixSelection,
  updateMatrixSelection,
  useStudyMatrix,
  useStudyReferences,
  useStudySummary,
} from '../hooks/use-study-results';
import { DesignUnavailable } from './design-controls';
import { MatrixFilterReport } from './matrix-filter-report';
import { MetricApprovalLink } from './metric-approval-link';
import type { ResponseHistoryTarget } from './response-history';
import { ResponseJobsPanel } from './response-jobs';
import { ResultsExport } from './results-export';
import {
  CohortRefusal,
  MatrixColumnChooser,
  MatrixControls,
  MatrixPageControls,
  MatrixReferenceChooser,
  MatrixTable,
} from './results-matrix';
import { SummaryFactorControls, SummaryView } from './results-summary';

const loading = () => <Skeleton className="h-8 w-36" />;
const CheckResult = dynamic(() => import('./check-result').then((m) => m.CheckResult), { loading });
const ResponseHistory = dynamic(() => import('./response-history').then((m) => m.ResponseHistory), {
  loading,
});

const StudyEffectsPanel = dynamic(() => import('./study-effects-panel'), {
  loading: () => (
    <p role="status" className="text-muted-foreground text-sm">
      Loading effects…
    </p>
  ),
});

function CommandFeedback({ command }: { command: ReturnType<typeof useResponseJobCommand> }) {
  return (
    <>
      {command.error && (
        <Alert variant="error">
          <AlertDescription>
            <p>{command.error}</p>
            {command.metricCode && <MetricApprovalLink code={command.metricCode} />}
            {command.diagnostics.length > 0 && (
              <ul className="mt-2 list-disc space-y-1 pl-5">
                {command.diagnostics.map((message, index) => (
                  <li key={`${index}:${message}`}>{message}</li>
                ))}
              </ul>
            )}
          </AlertDescription>
        </Alert>
      )}
      {command.message && (
        <p role="status" className="text-success text-sm">
          {command.message}
        </p>
      )}
    </>
  );
}

type ResultsPanelProps = { experiment: Experiment; active: boolean; captureId?: string };

function ResultsPanel({ experiment, active, captureId }: ResultsPanelProps) {
  const capabilities = useSessionCapabilities();
  const canRecompute = capabilities.can('responses.recompute');
  const canCancel = capabilities.can('response_jobs.cancel');
  const [view, setView] = useState(captureId ? 'effects' : 'matrix');
  const [selection, setSelection] = useState<MatrixSelection>(() =>
    emptyMatrixSelection(MATRIX_PAGE_SIZE)
  );
  const [selectedRunIds, setSelectedRunIds] = useState<string[]>([]);
  const [recomputeIds, setRecomputeIds] = useState<string[] | null>(null);
  const [summaryGrouping, setSummaryGrouping] = useState<{
    factorId: string;
    secondFactorId: string;
    conditionKind: ConditionKind;
  } | null>(null);
  const [denied, setDenied] = useState(false);
  const [history, setHistory] = useState<ResponseHistoryTarget | null>(null);

  const definitions = useResponseDefinitions(experiment.id, 0, false, active);
  const references = useStudyReferences(experiment.id, active);
  const factors = useDesignFactors(experiment.id, 0, false, active && view === 'summary');
  const activeFactors = factors.data?.data.factors;
  const { factorId, secondFactorId, conditionKind } = summaryGrouping ?? {
    factorId: activeFactors?.[0]?.id ?? '',
    secondFactorId: activeFactors?.[1]?.id ?? '',
    conditionKind: 'planned',
  };
  const matrix = useStudyMatrix(experiment, selection, active);
  const summary = useStudySummary(
    experiment,
    selection,
    factorId ? { factorId, conditionKind, secondFactorId } : null,
    active && view === 'summary' && Boolean(activeFactors)
  );
  const onDenied = useCallback(() => setDenied(true), []);
  const command = useResponseJobCommand({ experimentId: experiment.id, onDenied });

  const study = matrix.data;
  const catalog = useDesignCatalog(
    active && (Boolean(factorId) || Boolean(study?.factor_columns?.length))
  );
  const factorUnits = useMemo(
    () => Object.fromEntries((catalog.data ?? []).map((unit) => [unit.id, unit.symbol])),
    [catalog.data]
  );
  const refresh = useResponseRefresh(
    experiment,
    study,
    JSON.stringify(selection),
    active && canRecompute && !denied && !matrix.error,
    onDenied
  );
  const runNames = useMemo(
    () => new Map((study?.rows ?? []).map((row) => [row.id, row.name])),
    [study]
  );
  const responses = study?.responses ?? [];
  const chosenRecompute = responses
    .filter(({ id }) => recomputeIds?.includes(id) ?? true)
    .map(({ id }) => id);

  if (denied || isAccessRefusal(matrix.error)) return <DesignUnavailable />;

  function update(next: Partial<MatrixSelection>) {
    setSelection((current) => updateMatrixSelection(current, next));
    setSelectedRunIds([]);
  }
  function sortBy(sort: MatrixSort) {
    update({ sort });
  }
  const recomputeCommand: JobCommand = {
    kind: 'recompute',
    body: {
      run_ids: [...selectedRunIds],
      spec_version_ids: responses
        .filter((response) => chosenRecompute.includes(response.id))
        .map((response) => response.spec_version_id),
    },
    etag: experimentEtag(experiment),
  };
  async function recompute() {
    if (!study) return;
    await command.run(recomputeCommand);
  }

  return (
    <section aria-label="Prepared results" className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-medium">Prepared results</h2>
        {active && capabilities.can('artifacts.preview') && (
          <FeatureErrorBoundary featureName="Result review" minHeightClassName="min-h-8">
            <CheckResult experimentId={experiment.id} />
          </FeatureErrorBoundary>
        )}
      </div>
      {refresh.updated.size > 0 && (
        <p role="status" className="text-success text-sm">
          Results updated.
        </p>
      )}
      {refresh.refreshing && (
        <p role="status" className="text-muted-foreground text-sm">
          Refreshing this selection…
        </p>
      )}
      {(refresh.failed || refresh.command.error) && refresh.editable && (
        <Alert variant="error">
          <AlertDescription>
            <p>
              {refresh.failed
                ? 'A refresh failed or was canceled. The last successful results remain visible.'
                : refresh.command.error}
            </p>
            {refresh.command.metricCode ? (
              <MetricApprovalLink code={refresh.command.metricCode} />
            ) : (
              <Button
                variant="outline"
                size="sm"
                className="mt-2"
                disabled={refresh.command.busy}
                onClick={() =>
                  void (refresh.command.pendingRetry
                    ? refresh.command.retryPending()
                    : refresh.resubmit())
                }
              >
                {refresh.command.pendingRetry
                  ? 'Retry the saved refresh request'
                  : 'Resubmit refresh with current access'}
              </Button>
            )}
            {refresh.command.conflict && (
              <Button
                variant="outline"
                size="sm"
                className="mt-2 ml-2"
                onClick={() => void matrix.refetch()}
              >
                Reload results
              </Button>
            )}
          </AlertDescription>
        </Alert>
      )}
      {history && (
        <ResponseHistory
          key={`${history.runId}:${history.responseId}`}
          experimentId={experiment.id}
          target={history}
          onClose={() => setHistory(null)}
        />
      )}
      {Boolean(matrix.error || definitions.error || references.error) && (
        <LoadError
          error={matrix.error ?? definitions.error ?? references.error}
          onRetry={() => {
            if (matrix.error) void matrix.refetch();
            if (definitions.error) void definitions.refetch();
            if (references.error) void references.refetch();
          }}
        />
      )}
      <Tabs value={view} onValueChange={setView} className="min-w-0 gap-4">
        <TabsList aria-label="Result views" className="max-w-full">
          <TabsTrigger value="matrix">Matrix</TabsTrigger>
          <TabsTrigger value="summary">Summary</TabsTrigger>
          <TabsTrigger value="effects">Effects</TabsTrigger>
          <TabsTrigger value="jobs">Jobs</TabsTrigger>
        </TabsList>
        <TabsContent value="matrix" className="min-w-0 space-y-4">
          <MatrixColumnChooser
            definitions={definitions.data?.data.responses ?? []}
            selection={{
              ...selection,
              responseIds: selection.responseIds.length
                ? selection.responseIds
                : responses.map((response) => response.id),
            }}
            disabled={matrix.isFetching}
            onChange={(responseIds) => update({ responseIds, offset: 0 })}
          />
          <MatrixReferenceChooser
            references={references.data?.data.references ?? []}
            selection={selection}
            disabled={matrix.isFetching}
            onChange={(referenceRunIds) => update({ referenceRunIds, offset: 0 })}
          />
          <MatrixControls
            study={study}
            selection={selection}
            disabled={!study || matrix.isFetching || study.over_capacity}
            onChange={update}
          />
          {!study ? (
            !matrix.error && (
              <p role="status" className="text-muted-foreground text-sm">
                Loading results…
              </p>
            )
          ) : (
            <>
              <CohortRefusal study={study} />
              <MatrixFilterReport study={study} onHistory={setHistory} />
              {study.rows.length > 0 && (
                <MatrixTable
                  study={study}
                  completed={experiment.status === 'completed'}
                  factorUnits={factorUnits}
                  selection={selection}
                  selectedRunIds={selectedRunIds}
                  onSort={sortBy}
                  updatedCells={refresh.updated}
                  onHistory={(row, response) =>
                    setHistory({
                      runId: row.id,
                      runName: row.name,
                      responseId: response.id,
                      responseLabel: response.label,
                    })
                  }
                  onSelectRun={
                    canRecompute
                      ? (runId, selected) =>
                          setSelectedRunIds((current) =>
                            selected ? [...current, runId] : current.filter((id) => id !== runId)
                          )
                      : undefined
                  }
                />
              )}
              <MatrixPageControls
                study={study}
                selection={selection}
                disabled={matrix.isFetching}
                onChange={update}
              />
              <SaveEvidenceDialog
                disabled={matrix.isFetching || !canSaveResultsSelection(study)}
                build={() =>
                  resultsEvidenceDraft({
                    experimentId: experiment.id,
                    matrix: study,
                    title: `${study.experiment_name} responses`,
                  })
                }
              />
              {capabilities.can('artifacts.create') && !canSaveResultsSelection(study) && (
                <p className="text-muted-foreground text-sm">
                  This table uses a setting this version of the page cannot save. Reload the page to
                  save it as an artifact.
                </p>
              )}
              {canRecompute && responses.length > 0 && (
                <section
                  aria-label="Recompute selection"
                  className="space-y-3 rounded-md border p-4"
                >
                  <h3 className="text-sm font-medium">Recompute selected runs</h3>
                  <fieldset className="space-y-2" disabled={command.busy}>
                    <legend className="text-xs font-medium">
                      Responses ({chosenRecompute.length} of {responses.length} shown columns)
                    </legend>
                    <ul className="flex flex-wrap gap-x-4 gap-y-2">
                      {responses.map((response) => (
                        <li key={response.id}>
                          <label className="flex items-center gap-2 text-sm">
                            <input
                              type="checkbox"
                              checked={chosenRecompute.includes(response.id)}
                              onChange={(event) =>
                                setRecomputeIds(
                                  event.target.checked
                                    ? [...chosenRecompute, response.id]
                                    : chosenRecompute.filter((id) => id !== response.id)
                                )
                              }
                            />
                            <span className="max-w-48 truncate" title={response.label}>
                              {response.label}
                            </span>
                          </label>
                        </li>
                      ))}
                    </ul>
                  </fieldset>
                  <Button
                    type="button"
                    disabled={command.busy || !selectedRunIds.length || !chosenRecompute.length}
                    onClick={() => void recompute()}
                  >
                    {command.busy
                      ? 'Requesting…'
                      : command.isPending(recomputeCommand)
                        ? 'Retry the saved request'
                        : `Recompute ${countLabel(selectedRunIds.length, 'run')}`}
                  </Button>
                  {command.conflict && (
                    <Button
                      type="button"
                      variant="outline"
                      onClick={() => {
                        command.reset();
                        void matrix.refetch();
                      }}
                    >
                      Reload results
                    </Button>
                  )}
                  <CommandFeedback command={command} />
                </section>
              )}
              <ResultsExport
                experimentId={experiment.id}
                selection={{
                  ...selection,
                  factorVersionIds:
                    study.selection.factor_version_ids ?? selection.factorVersionIds,
                  responseIds: study.responses.map((response) => response.id),
                }}
                disabled={matrix.isFetching}
                onDenied={onDenied}
              />
            </>
          )}
        </TabsContent>
        <TabsContent value="summary" className="min-w-0 space-y-4">
          <SummaryFactorControls
            factors={activeFactors ?? []}
            factorId={factorId}
            secondFactorId={secondFactorId}
            onSecondFactorChange={(nextFactor) =>
              setSummaryGrouping({ factorId, secondFactorId: nextFactor, conditionKind })
            }
            conditionKind={conditionKind}
            disabled={!activeFactors || summary.isFetching}
            onChange={(nextFactor, nextKind) =>
              setSummaryGrouping({
                factorId: nextFactor,
                secondFactorId: !nextFactor || nextFactor === secondFactorId ? '' : secondFactorId,
                conditionKind: nextKind,
              })
            }
          />
          {!activeFactors && factors.error ? (
            <LoadError error={factors.error} onRetry={() => void factors.refetch()} />
          ) : summary.error ? (
            <LoadError error={summary.error} onRetry={() => void summary.refetch()} />
          ) : activeFactors && summary.data ? (
            <SummaryView summary={summary.data} factorUnits={factorUnits} />
          ) : (
            <p role="status" className="text-muted-foreground text-sm">
              Loading summary…
            </p>
          )}
        </TabsContent>
        <TabsContent value="effects" className="min-w-0 space-y-4">
          {active && view === 'effects' && (
            <StudyEffectsPanel experiment={experiment} captureId={captureId} />
          )}
        </TabsContent>
        <TabsContent value="jobs" className="min-w-0 space-y-3">
          <ResponseJobsPanel
            experimentId={experiment.id}
            responses={responses}
            runNames={runNames}
            canCancel={canCancel}
            command={command}
            active={active && view === 'jobs'}
          />
          <CommandFeedback command={command} />
        </TabsContent>
      </Tabs>
    </section>
  );
}

export function StudyResults({ experiment, active, captureId }: ResultsPanelProps) {
  const { scopeKey, principal } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  const role = principal?.active_workspace?.role;
  return (
    <ResultsPanel
      key={`${scopeKey}:${role}:${experiment.id}:${capabilities.retains('responses.recompute')}`}
      experiment={experiment}
      active={active}
      captureId={captureId}
    />
  );
}
