'use client';

import { IconArrowsLeftRight, IconRoute2 } from '@tabler/icons-react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { usePublishBreadcrumbTitle } from '@/components/breadcrumb-title-provider';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ExperimentDesign } from './components/experiment-design';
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

function RunsSection({ experiment }: { experiment: Experiment }) {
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

  return (
    <section aria-labelledby="experiment-runs-heading" className="min-w-0 space-y-3">
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-2">
        <h2 id="experiment-runs-heading" className="text-sm font-medium">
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
        </TabsContent>
        <TabsContent value="runs" className="min-w-0">
          <RunsSection key={experiment.id} experiment={experiment} />
        </TabsContent>
        <TabsContent value="design" forceMount hidden={tab !== 'design'} className="min-w-0">
          <ExperimentDesign experiment={experiment} active={tab === 'design'} />
        </TabsContent>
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
