'use client';

import { ExperimentDesignExport } from './components/experiment-design-export';
import { ExperimentMove } from './components/experiment-move';
import { ExperimentDuplicate } from './components/experiment-duplicate';
import { ExperimentReferences } from './components/experiment-references';
import { ExperimentLifecycle } from './components/experiment-lifecycle';
import { ExperimentCompletions } from './components/experiment-completions';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { IconArrowsLeftRight, IconRoute2, IconTableImport } from '@tabler/icons-react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useCurrentUser } from '@/providers/auth-provider';
import { designReadOnlyReason } from './lib/design-utils';
import { ExperimentRunBinding } from './components/experiment-run-binding';
import { ExperimentRunUnassign } from './components/experiment-run-unassign';
import { usePublishBreadcrumbTitle } from '@/components/breadcrumb-title-provider';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ExperimentDesign } from './components/experiment-design';
import { ExperimentResponses } from './components/experiment-responses';
import { StudyResults } from './components/study-results';
import { formatRunTimestamp, runTimestampTitle } from '@/features/runs/lib/run-utils';
import { UuidSchema } from '@/lib/validation/common.schema';
import type { Experiment } from '@/lib/validation/experiments.schema';
import { MAX_COMPARISON_RUNS, type RunSummary } from '@/lib/validation/runs.schema';
import {
  ExperimentDetailSkeleton,
  ExperimentLoadError,
  ExperimentNotFound,
} from './components/experiment-detail-states';
import { ExperimentRunsTable } from './components/experiment-runs-table';
import { ExperimentStatusBadge } from './components/experiment-status-badge';
import { ExperimentAuthoring } from './components/experiment-authoring';
import { ExperimentActivity } from './components/experiment-activity';
import { LibraryFooter } from './components/library-footer';
import { isExperimentNotFound, useExperiment } from './hooks/use-experiment';
import { EXPERIMENT_RUNS_PAGE_SIZE, useExperimentRuns } from './hooks/use-experiment-runs';
import {
  compareHref,
  experimentDisplayName,
  experimentRunsHref,
  isExperimentAccessError,
  runCountLabel,
} from './lib/experiment-utils';

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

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

function DescriptionSection({ experiment }: { experiment: Experiment }) {
  const description = experiment.description?.trim();
  return (
    <section aria-labelledby="experiment-description-heading" className="min-w-0">
      <h2 id="experiment-description-heading" className="text-sm font-medium">
        Description
      </h2>
      {description ? (
        <p
          className="mt-1.5 max-w-prose text-sm whitespace-pre-line break-words [overflow-wrap:anywhere]"
          data-testid="experiment-description"
        >
          {description}
        </p>
      ) : (
        <p className="text-muted-foreground mt-1.5 text-sm">No description.</p>
      )}
    </section>
  );
}

function RunsSession({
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
  const response = isExperimentAccessError(query.error) ? undefined : query.data;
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
    if (isExperimentAccessError(query.error)) {
      setUnassignRun(null);
      setBindingPending(false);
      setUnassignPending(false);
      setUnassigned(false);
      unassignFocus.current = null;
    }
  }, [query.error]);

  if (isExperimentAccessError(query.error)) {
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

function ExperimentDetailContent({ experimentId }: { experimentId: string }) {
  // A malformed id is a 422 server-side; it can name nothing, so it reads as not found
  // without a request.
  const validId = UuidSchema.safeParse(experimentId).success ? experimentId : null;
  const query = useExperiment(validId);
  const [tab, setTab] = useState('overview');
  const [bindingRequest, setBindingRequest] = useState(0);
  const capabilities = useSessionCapabilities();
  // No tab and no read while the session does not advertise response reads; a hidden
  // capability leaves nothing behind, not even a placeholder.
  const showResults = capabilities.retains('responses.read');
  // Same rule for screening: without the capability there is no link and no placeholder.
  const showImports = capabilities.retains('screening.imports.read');
  useEffect(() => {
    if (!showResults && tab === 'results') setTab('overview');
  }, [showResults, tab]);
  const experiment = isExperimentAccessError(query.error) ? undefined : query.data;

  usePublishBreadcrumbTitle(experiment ? experimentDisplayName(experiment) : null);

  if (!validId || (query.error && isExperimentNotFound(query.error))) {
    return <ExperimentNotFound />;
  }
  if (query.error) {
    return (
      <ExperimentLoadError
        message={errorMessage(query.error, 'Failed to load experiment')}
        onRetry={() => void query.refetch()}
      />
    );
  }
  if (!experiment) return <ExperimentDetailSkeleton />;

  const meta = [
    {
      label: 'Created',
      value: formatRunTimestamp(experiment.created_at),
      title: runTimestampTitle(experiment.created_at),
    },
    {
      label: 'Updated',
      value: formatRunTimestamp(experiment.updated_at),
      title: runTimestampTitle(experiment.updated_at),
    },
    ...(
      [
        ['Started', experiment.started_at],
        ['Last completed', experiment.completed_at],
        ['Last archived', experiment.archived_at],
      ] as const
    ).flatMap(([label, timestamp]) =>
      timestamp
        ? [{ label, value: formatRunTimestamp(timestamp), title: runTimestampTitle(timestamp) }]
        : []
    ),
  ];

  return (
    <div className="min-w-0 space-y-6" data-testid="experiment-detail-page">
      <PageHeader
        title={experimentDisplayName(experiment)}
        titleProps={{
          'data-testid': 'experiment-detail-title',
          className: 'text-[1.875rem] leading-[1.1] tracking-[-0.015em]',
        }}
        titleAside={<ExperimentStatusBadge status={experiment.status} className="text-xs" />}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ExperimentAuthoring experiment={experiment} />
            <ExperimentLifecycle experiment={experiment} />
            <ExperimentDuplicate experiment={experiment} />
            <ExperimentDesignExport experimentId={experiment.id} />
            {showImports && (
              <Button variant="outline" size="sm" asChild>
                <Link href={`/experiments/${encodeURIComponent(experiment.id)}/imports`}>
                  <IconTableImport aria-hidden="true" />
                  Screening import
                </Link>
              </Button>
            )}
            <Button variant="outline" size="sm" asChild>
              <Link href={experimentRunsHref(experiment.id)}>
                <IconRoute2 aria-hidden="true" />
                View in Runs
              </Link>
            </Button>
          </div>
        }
      >
        <div
          className="text-muted-foreground mt-[7px] flex min-w-0 flex-wrap items-baseline gap-x-2 text-xs"
          data-testid="experiment-detail-facts"
        >
          <span>
            <span className="font-mono tabular-nums">
              {experiment.run_count.toLocaleString('en-GB')}
            </span>{' '}
            {experiment.run_count === 1 ? 'run' : 'runs'}
          </span>
        </div>
        <dl className="mt-[13px] flex min-w-0 flex-wrap gap-x-[26px] gap-y-2.5">
          {meta.map((entry) => (
            <div key={entry.label}>
              <dt className="text-muted-foreground text-xs">{entry.label}</dt>
              <dd className="mt-px font-mono text-[13px] tabular-nums" title={entry.title}>
                {entry.value}
              </dd>
            </div>
          ))}
        </dl>
      </PageHeader>

      <Tabs value={tab} onValueChange={setTab} className="min-w-0 gap-5">
        <TabsList aria-label="Experiment sections" className="max-w-full">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="runs">Runs</TabsTrigger>
          <TabsTrigger value="design">Design</TabsTrigger>
          {showResults && <TabsTrigger value="results">Results</TabsTrigger>}
          <TabsTrigger value="activity">Activity</TabsTrigger>
        </TabsList>
        <TabsContent value="overview" className="min-w-0 space-y-5">
          <section aria-label="Study overview" className="space-y-4">
            <div>
              <h2 className="text-sm font-medium">Objective</h2>
              <p className="mt-1.5 max-w-prose whitespace-pre-wrap break-words text-sm">
                {experiment.objective || 'No objective set.'}
              </p>
            </div>
            <dl className="grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <dt className="text-muted-foreground text-xs">Experiment type</dt>
                <dd className="mt-1 capitalize">
                  {experiment.experiment_type.replaceAll('_', ' ')}
                </dd>
              </div>
              <div>
                <dt className="text-muted-foreground text-xs">Program</dt>
                <dd className="mt-1 break-words">{experiment.program || 'Not set'}</dd>
              </div>
              <div>
                <dt className="text-muted-foreground text-xs">Owner</dt>
                <dd className="mt-1 break-words">
                  {experiment.owner?.display_name ?? 'Not assigned'}
                  {experiment.owner && !experiment.owner.is_active && (
                    <span className="ml-2 rounded border px-1.5 text-xs">Inactive</span>
                  )}
                </dd>
              </div>
              <div>
                <dt className="text-muted-foreground text-xs">Predecessor</dt>
                <dd className="mt-1 break-words">
                  {experiment.predecessor ? (
                    <Link
                      className="text-primary underline underline-offset-4"
                      href={`/experiments/${experiment.predecessor.id}`}
                    >
                      {experiment.predecessor.name}
                    </Link>
                  ) : (
                    'Not assigned'
                  )}
                </dd>
              </div>
            </dl>
            {experiment.legacy_status && (
              <p className="text-muted-foreground text-xs">
                Original status: {experiment.legacy_status}
              </p>
            )}
          </section>
          <DescriptionSection experiment={experiment} />
          <ExperimentCompletions experimentId={experiment.id} />
        </TabsContent>
        <TabsContent value="runs" forceMount hidden={tab !== 'runs'} className="min-w-0 space-y-5">
          <RunsSession experiment={experiment} bindingRequest={bindingRequest} />
          <div className="mt-5">
            <ExperimentMove experiment={experiment} />
          </div>
          <ExperimentReferences experiment={experiment} active={tab === 'runs'} />
        </TabsContent>
        <TabsContent value="design" forceMount hidden={tab !== 'design'} className="min-w-0">
          <ExperimentDesign
            experiment={experiment}
            active={tab === 'design'}
            onAssignRuns={() => {
              setTab('runs');
              setBindingRequest((value) => value + 1);
            }}
          />
        </TabsContent>
        {showResults && (
          <TabsContent
            value="results"
            forceMount
            hidden={tab !== 'results'}
            className="min-w-0 space-y-6"
          >
            <ExperimentResponses experiment={experiment} active={tab === 'results'} />
            <StudyResults experiment={experiment} active={tab === 'results'} />
          </TabsContent>
        )}
        <TabsContent value="activity" className="min-w-0">
          <ExperimentActivity key={`activity-${experiment.id}`} experimentId={experiment.id} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

export default function ExperimentDetailView({ experimentId }: { experimentId: string }) {
  return (
    <PageContainer className="min-w-0">
      <ExperimentDetailContent experimentId={experimentId} />
    </PageContainer>
  );
}
