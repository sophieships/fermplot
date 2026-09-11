'use client';

import { IconArrowsLeftRight } from '@tabler/icons-react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { isAccessRefusal } from '@/lib/api/errors';
import type { Experiment } from '@/lib/validation/experiments.schema';
import { MAX_COMPARISON_RUNS, type RunSummary } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { EXPERIMENT_RUNS_PAGE_SIZE, useExperimentRuns } from '../hooks/use-experiment-runs';
import { designReadOnlyReason } from '../lib/design-utils';
import { errorMessage, compareHref, experimentRunsHref, runCountLabel } from '../lib/experiment-utils';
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
  const { principal } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  const readOnlyReason = designReadOnlyReason(experiment.status, principal?.active_workspace?.role);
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
  const router = useRouter();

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
      <Alert variant="error" className="flex items-center gap-3">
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
              {total.toLocaleString('en-GB')}
            </span>
          ) : null}
        </h2>
        <span className="flex-1" />
        {compareIds ? (
          <Button
            size="sm"
            onClick={() => router.push(compareHref(compareIds))}
            data-testid="experiment-compare-all"
          >
            <IconArrowsLeftRight aria-hidden="true" />
            Compare {runCountLabel(compareIds.length)}
          </Button>
        ) : total > MAX_COMPARISON_RUNS ? (
          <p className="text-muted-foreground text-xs" data-testid="experiment-compare-cap">
            Compare takes at most{' '}
            <span className="font-mono tabular-nums">{MAX_COMPARISON_RUNS}</span> runs.{' '}
            <Link
              href={experimentRunsHref(experiment.id)}
              className="text-primary underline underline-offset-4 hover:text-primary/80"
            >
              Choose a set in Runs
            </Link>
          </p>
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
          Run unassigned. Its planned unit and conditions remain in this study.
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
      {query.error ? (
        <Alert variant="error" className="flex items-center gap-3">
          <AlertDescription className="flex-1">
            {response ? 'Could not refresh runs: ' : 'Could not load runs: '}
            {errorMessage(query.error, 'Failed to load runs')}
          </AlertDescription>
          <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
            Retry
          </Button>
        </Alert>
      ) : null}
      {!query.error || response ? (
        <ExperimentRunsTable
          runs={runs}
          assignmentAction={
            unassignReason
              ? undefined
              : (run) => (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={
                      bindingPending ||
                      unassignPending ||
                      run.status === 'running' ||
                      run.status === 'archived'
                    }
                    title={
                      run.status === 'running'
                        ? 'Running runs cannot be unassigned.'
                        : run.status === 'archived'
                          ? 'Archived runs cannot be unassigned.'
                          : undefined
                    }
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
                <p className="text-muted-foreground text-xs">
                  Archived runs stay out of this list and the run count.
                </p>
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

