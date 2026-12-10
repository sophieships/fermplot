import { IconArrowsLeftRight } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { experimentTreatmentsQueryOptions } from '@/lib/api/endpoints/experiment-treatments';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import type { RunSummary } from '@/lib/api/endpoints/runs';
import { isAccessRefusal } from '@/lib/api/errors';
import { countLabel } from '@/lib/count-label';
import { formatCount } from '@/lib/format-number';
import {
  MAX_COMPARISON_RUNS,
  MAX_TREATMENT_RUNS,
  MAX_TREATMENTS,
  TREATMENT_COMPARISON_LIMIT_MESSAGE,
} from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { EXPERIMENT_RUNS_PAGE_SIZE, useExperimentRuns } from '../hooks/use-experiment-runs';
import { designReadOnlyReason } from '../lib/design-utils';
import { compareLink, experimentRunsLink, homeTreatmentSelection } from '../lib/experiment-utils';
import { ExperimentRunBinding } from './experiment-run-binding';
import { ExperimentRunUnassign } from './experiment-run-unassign';
import { ExperimentRunsTable } from './experiment-runs-table';
import { LibraryFooter } from './library-footer';

/** The ids to hand Compare, or null: never a subset the reader did not choose. */
function comparableRunIds(
  runs: readonly RunSummary[],
  offset: number,
  total: number
): string[] | null {
  if (total < 2 || total > MAX_COMPARISON_RUNS) return null;
  if (offset !== 0 || runs.length !== total) return null;
  return runs.map((run) => run.id);
}

export function ExperimentRunsSection({
  experiment,
  bindingRequest,
}: {
  experiment: Experiment;
  bindingRequest: number;
}) {
  const { scopeKey, principal } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  return (
    <RunsSection
      key={`${scopeKey}:${principal?.active_workspace?.role}:${experiment.id}:${capabilities.retains('experiments.bind')}:${capabilities.retains('experiments.unassign')}`}
      experiment={experiment}
      bindingRequest={bindingRequest}
    />
  );
}
function RunsSection({
  experiment,
  bindingRequest,
}: {
  experiment: Experiment;
  bindingRequest: number;
}) {
  const { principal, scopeKey } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  const readOnlyReason = designReadOnlyReason(experiment, principal?.active_workspace?.role);
  const bindingReason =
    readOnlyReason ??
    (capabilities.can('experiments.bind') ? null : capabilities.writeUnavailableReason);
  const unassignReason =
    readOnlyReason ??
    (capabilities.can('experiments.unassign') ? null : capabilities.writeUnavailableReason);
  const [bindingPending, setBindingPending] = useState(false),
    [unassignPending, setUnassignPending] = useState(false);
  const [unassignRun, setUnassignRun] = useState<RunSummary | null>(null),
    [unassigned, setUnassigned] = useState(false);
  const bindingPendingChanged = useCallback((pending: boolean) => {
    setBindingPending(pending);
    if (pending) setUnassigned(false);
  }, []);
  const unassignFocus = useRef<HTMLButtonElement | null>(null);
  const runsHeading = useRef<HTMLHeadingElement | null>(null);
  const closeUnassign = useCallback(() => {
    setUnassignRun(null);
    setUnassignPending(false);
  }, []);
  const restoreUnassignFocus = useCallback(() => {
    if (unassignFocus.current?.isConnected) unassignFocus.current.focus();
    else runsHeading.current?.focus();
  }, []);

  const [offset, setOffset] = useState(0);
  const query = useExperimentRuns(experiment.id, offset);
  const response = isAccessRefusal(query.error) ? undefined : query.data;
  const runs = response?.runs ?? [];
  const total = response?.total ?? 0;
  const page = Math.floor(offset / EXPERIMENT_RUNS_PAGE_SIZE) + 1;
  const compareIds = response ? comparableRunIds(runs, response.offset, total) : null;
  const treatments = useQuery({
    ...experimentTreatmentsQueryOptions(scopeKey, experiment.id),
    enabled: total > 0,
  });
  const { runIds: homeIds, treatmentCount } = homeTreatmentSelection(
    treatments.isError ? [] : (treatments.data ?? [])
  );
  const treatmentLimitExceeded =
    homeIds.length > MAX_TREATMENT_RUNS || treatmentCount > MAX_TREATMENTS;
  const treatmentLimitId = useId();
  const navigate = useNavigate();

  useEffect(() => {
    if (!response || query.isPlaceholderData) return;
    const lastOffset =
      Math.max(Math.ceil(response.total / EXPERIMENT_RUNS_PAGE_SIZE) - 1, 0) *
      EXPERIMENT_RUNS_PAGE_SIZE;
    if (offset > lastOffset) setOffset(lastOffset);
  }, [offset, query.isPlaceholderData, response]);

  useEffect(() => {
    if (isAccessRefusal(query.error)) {
      setUnassignRun(null);
      setBindingPending(false);
      setUnassignPending(false);
      setUnassigned(false);
      unassignFocus.current = null;
    }
  }, [query.error]);

  if (isAccessRefusal(query.error)) {
    return (
      <Alert variant="error" layout="row">
        <AlertDescription className="flex-1">This experiment is unavailable.</AlertDescription>
        <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
          Retry
        </Button>
      </Alert>
    );
  }

  return (
    <section aria-labelledby="experiment-runs-heading" className="min-w-0 space-y-3">
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-2">
        <h2
          id="experiment-runs-heading"
          ref={runsHeading}
          tabIndex={-1}
          className="text-sm font-medium"
        >
          Runs
          {response ? (
            <span className="text-muted-foreground ml-2 font-mono text-xs tabular-nums">
              {formatCount(total)}
            </span>
          ) : null}
        </h2>
        <span className="flex-1" />
        {compareIds ? (
          <Button
            size="sm"
            onClick={() => void navigate(compareLink(compareIds))}
            data-testid="experiment-compare-all"
          >
            <IconArrowsLeftRight aria-hidden="true" />
            Compare {countLabel(compareIds.length, 'run')}
          </Button>
        ) : total > MAX_COMPARISON_RUNS ? (
          <p className="text-muted-foreground text-xs" data-testid="experiment-compare-cap">
            Compare takes at most{' '}
            <span className="font-mono tabular-nums">{MAX_COMPARISON_RUNS}</span> runs.{' '}
            <Link
              {...experimentRunsLink(experiment.id)}
              className="text-primary underline underline-offset-4 hover:text-primary/80"
            >
              Choose a set in Runs
            </Link>
          </p>
        ) : null}
        {treatmentLimitExceeded ? (
          <>
            <Button size="sm" disabled aria-describedby={treatmentLimitId}>
              Compare by treatment
            </Button>
            <span id={treatmentLimitId} className="text-xs text-muted-foreground">
              {TREATMENT_COMPARISON_LIMIT_MESSAGE}
            </span>
          </>
        ) : homeIds.length > 0 ? (
          <Button size="sm" variant="outline" asChild>
            <Link {...compareLink(homeIds, 'treatment')}>Compare by treatment</Link>
          </Button>
        ) : null}
      </div>

      <ExperimentRunBinding
        experiment={experiment}
        readOnlyReason={
          bindingReason ||
          (unassignPending
            ? 'Recover the pending unassignment before assigning another run.'
            : null)
        }
        openRequest={bindingRequest}
        onPendingChange={bindingPendingChanged}
      />
      {readOnlyReason && <p className="text-muted-foreground text-sm">{readOnlyReason}</p>}
      {unassigned && (
        <p role="status" className="text-success text-sm">
          Run unassigned.
        </p>
      )}
      {!unassignReason && (bindingPending || unassignPending) && (
        <p className="text-muted-foreground text-sm">
          {bindingPending
            ? 'Recover the pending assignment before unassigning a run.'
            : 'Recover the pending unassignment before unassigning another run.'}
        </p>
      )}
      {unassignRun && (
        <ExperimentRunUnassign
          key={unassignRun.id}
          experiment={experiment}
          run={unassignRun}
          readOnlyReason={unassignReason}
          onClose={closeUnassign}
          onPendingChange={setUnassignPending}
          onRestoreFocus={restoreUnassignFocus}
          onUnassigned={() => setUnassigned(true)}
        />
      )}
      {query.error ? <LoadError error={query.error} onRetry={() => void query.refetch()} /> : null}
      {!query.error || response ? (
        <ExperimentRunsTable
          runs={runs}
          assignmentAction={
            unassignReason
              ? undefined
              : (run) =>
                  run.status === 'running' || run.status === 'archived' ? (
                    <span className="text-muted-foreground text-xs">
                      {run.status === 'running'
                        ? 'Unassign after the run ends'
                        : 'Archived runs cannot be unassigned'}
                    </span>
                  ) : (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={bindingPending || unassignPending}
                      aria-label={`Unassign ${run.name}`}
                      onClick={(event) => {
                        unassignFocus.current = event.currentTarget;
                        setUnassigned(false);
                        setUnassignRun(run);
                      }}
                    >
                      Unassign
                    </Button>
                  )
          }
          loading={query.isFetching}
          emptyBody={
            response && total === 0 ? (
              <div
                className="flex h-40 flex-col items-center justify-center gap-2 px-4 text-center"
                data-testid="experiment-runs-empty"
              >
                <p className="text-sm">No runs are linked to this experiment.</p>
              </div>
            ) : (
              <div className="h-40" />
            )
          }
          footer={
            response && total > 0 ? (
              <LibraryFooter
                rangeStart={response.offset + 1}
                rangeEnd={Math.min(response.offset + runs.length, total)}
                total={total}
                noun="runs"
                emptyLabel="No runs"
                page={page}
                pageCount={Math.max(Math.ceil(total / EXPERIMENT_RUNS_PAGE_SIZE), 1)}
                pagesLabel="Experiment run pages"
                onPageChange={(next) => setOffset((next - 1) * EXPERIMENT_RUNS_PAGE_SIZE)}
              />
            ) : null
          }
        />
      ) : null}
    </section>
  );
}
