'use client';

import { IconRoute2 } from '@tabler/icons-react';
import { getRouteApi, Link } from '@tanstack/react-router';
import { useState } from 'react';
import { usePublishBreadcrumbTitle } from '@/components/breadcrumb-title-provider';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { isExperimentNotFound, useExperiment } from '@/hooks/use-experiment';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { isAccessRefusal } from '@/lib/api/errors';
import { pluralize } from '@/lib/count-label';
import { formatCount } from '@/lib/format-number';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import { humanizeCode } from '@/lib/status';
import { UuidSchema } from '@/lib/validation/common.schema';
import { ExperimentActivity } from './components/experiment-activity';
import { ExperimentAuthoring } from './components/experiment-authoring';
import { ExperimentCompletions } from './components/experiment-completions';
import { ExperimentDesign } from './components/experiment-design';
import { ExperimentDesignExport } from './components/experiment-design-export';
import {
  ExperimentDetailSkeleton,
  ExperimentNotFound,
} from './components/experiment-detail-states';
import { ExperimentDuplicate } from './components/experiment-duplicate';
import { ExperimentLifecycle } from './components/experiment-lifecycle';
import { ExperimentMove } from './components/experiment-move';
import { ExperimentReferences } from './components/experiment-references';
import { ExperimentResponses } from './components/experiment-responses';
import { ExperimentRunsSection } from './components/experiment-runs-section';
import { ExperimentStatusBadge } from './components/experiment-status-badge';
import { StudyResults } from './components/study-results';
import { experimentDisplayName, experimentRunsLink } from './lib/experiment-utils';

const experimentRoute = getRouteApi('/_dashboard/experiments/$id');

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

function ExperimentDetailContent({
  experimentId,
  initialTab,
  captureId,
}: {
  experimentId: string;
  initialTab: 'results' | 'overview';
  captureId?: string;
}) {
  // A malformed id is a 422 server-side; it can name nothing, so it reads as not found
  // without a request.
  const validId = UuidSchema.safeParse(experimentId).success ? experimentId : null;
  const query = useExperiment(validId);
  const [selectedTab, setTab] = useState<string>(initialTab);
  const [bindingRequest, setBindingRequest] = useState(0);
  const capabilities = useSessionCapabilities();
  // No tab and no read while the session does not advertise response reads; a hidden
  // capability leaves nothing behind, not even a placeholder.
  const showResults = capabilities.retains('responses.read');
  const tab = !showResults && selectedTab === 'results' ? 'overview' : selectedTab;
  if (!showResults && !capabilities.isLoading && selectedTab === 'results') setTab('overview');
  const experiment = isAccessRefusal(query.error) ? undefined : query.data;

  usePublishBreadcrumbTitle(experiment ? experimentDisplayName(experiment) : null);

  if (!validId || (query.error && isExperimentNotFound(query.error))) {
    return <ExperimentNotFound />;
  }
  if (query.error) {
    return <LoadError error={query.error} onRetry={() => void query.refetch()} />;
  }
  if (!experiment) return <ExperimentDetailSkeleton />;

  const meta = [
    {
      label: 'Created',
      value: formatTimestamp(experiment.created_at),
      title: timestampTitle(experiment.created_at),
    },
    {
      label: 'Updated',
      value: formatTimestamp(experiment.updated_at),
      title: timestampTitle(experiment.updated_at),
    },
    ...(
      [
        ['Started', experiment.started_at],
        ['Last completed', experiment.completed_at],
        ['Last archived', experiment.archived_at],
      ] as const
    ).flatMap(([label, timestamp]) =>
      timestamp
        ? [{ label, value: formatTimestamp(timestamp), title: timestampTitle(timestamp) }]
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
        titleAside={<ExperimentStatusBadge status={experiment.status} />}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ExperimentAuthoring experiment={experiment} />
            <ExperimentLifecycle experiment={experiment} />
            <ExperimentDuplicate experiment={experiment} />
            <ExperimentDesignExport experimentId={experiment.id} />
            <Button variant="outline" size="sm" asChild>
              <Link {...experimentRunsLink(experiment.id)}>
                <IconRoute2 aria-hidden="true" />
                View in runs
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
            <span className="font-mono tabular-nums">{formatCount(experiment.run_count)}</span>{' '}
            {pluralize(experiment.run_count, 'run')}
          </span>
        </div>
        <dl className="mt-[13px] flex min-w-0 flex-wrap gap-x-6.5 gap-y-2.5">
          {meta.map((entry) => (
            <div key={entry.label}>
              <dt className="text-muted-foreground text-xs">{entry.label}</dt>
              <dd className="mt-px font-mono text-mono tabular-nums" title={entry.title}>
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
          <section aria-label="Experiment overview" className="space-y-4">
            <div>
              <h2 className="text-sm font-medium">Objective</h2>
              <p className="mt-1.5 max-w-prose whitespace-pre-wrap break-words text-sm">
                {experiment.objective || 'No objective set.'}
              </p>
            </div>
            <dl className="grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <dt className="text-muted-foreground text-xs">Experiment type</dt>
                <dd className="mt-1">{humanizeCode(experiment.experiment_type)}</dd>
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
                      to="/experiments/$id"
                      params={{ id: experiment.predecessor.id }}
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
          <ExperimentRunsSection experiment={experiment} bindingRequest={bindingRequest} />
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
            <StudyResults
              experiment={experiment}
              active={tab === 'results'}
              captureId={captureId}
            />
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
  const search = experimentRoute.useSearch({ shouldThrow: false });
  const captureId = UuidSchema.safeParse(search?.effectsCapture).data;
  const initialTab = search?.tab === 'results' ? 'results' : 'overview';
  return (
    <PageContainer className="min-w-0">
      <ExperimentDetailContent
        key={`${initialTab}:${captureId ?? ''}`}
        experimentId={experimentId}
        initialTab={initialTab}
        captureId={captureId}
      />
    </PageContainer>
  );
}
