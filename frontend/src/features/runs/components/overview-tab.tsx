import { IconChevronRight } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import type * as React from 'react';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { StatusBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Skeleton } from '@/components/ui/skeleton';
import { ExperimentLink } from '@/features/runs/components/experiment-link';
import {
  ANALYSIS_READ_DENIED,
  isAnalysisReadDenied,
  useRunAnalysisRuns,
} from '@/features/runs/hooks/use-run-analysis';
import { CORPUS_DETAILS, corpusValue, OPTIONAL_DETAILS } from '@/features/runs/lib/run-corpus';
import { useRunFactCatalog } from '@/hooks/use-run-fact-catalog';
import { analysisRunLabel } from '@/lib/analysis-kinds';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { countLabel } from '@/lib/count-label';
import { formatFieldValue } from '@/lib/format-field';
import { NO_VALUE } from '@/lib/format-measurement';
import {
  formatTimestamp,
  formatTimestampIn,
  resolveTimeZone,
  timestampTitle,
} from '@/lib/format-timestamp';
import { humanizeCode } from '@/lib/status';
import { cn } from '@/lib/utils';

function LatestAnalysisSummary({ runId }: { runId: string }) {
  // limit 1: every listed run carries its whole nested `results` tree.
  const { data, isPending, isError, error, refetch } = useRunAnalysisRuns(runId, 1);
  const latest = data?.analysis_runs[0];
  const warningCount = latest?.warnings?.length ?? 0;

  let summary: React.ReactNode;
  if (isPending) {
    summary = <Skeleton className="mt-0.5 h-4 w-48" />;
  } else if (isError && isAnalysisReadDenied(error)) {
    summary = (
      <span className="min-w-0 break-words text-muted-foreground">{ANALYSIS_READ_DENIED}</span>
    );
  } else if (isError) {
    summary = <LoadError error={error} onRetry={() => void refetch()} />;
  } else if (!latest) {
    summary = <span className="text-muted-foreground">No analysis yet</span>;
  } else {
    summary = (
      <span>
        {analysisRunLabel(latest)} &middot; {latest.status} &middot;{' '}
        {formatTimestamp(latest.created_at)}
        {warningCount > 0 && ` · ${countLabel(warningCount, 'warning')}`}
      </span>
    );
  }

  return (
    <div className="min-w-0 max-w-full sm:col-span-2" data-testid="latest-analysis-summary">
      <dt className="min-w-0 max-w-full break-words text-muted-foreground">Latest analysis</dt>
      <dd className="mt-0.5 flex min-w-0 max-w-full flex-wrap items-center gap-2 break-words text-sm font-medium">
        {summary}
        <Button asChild variant="link" size="sm" className="h-auto">
          <Link
            to="/runs/$id"
            params={{ id: runId }}
            search={{ tab: 'analysis' }}
            data-testid="open-analysis-tab"
          >
            Open analysis
          </Link>
        </Button>
      </dd>
    </div>
  );
}

export function OverviewTab({ run }: { run: RunDetail }) {
  const [provenanceOpen, setProvenanceOpen] = useState(false);
  const metadata = run.metadata;
  const modes = useRunFactCatalog('operationModes', Boolean(run.operation_mode));
  const modeLabel = modes.data?.find((row) => row.code === run.operation_mode)?.label;
  const corpusDetails = CORPUS_DETAILS.map(
    ([key, label]) => [label, corpusValue(metadata, key)] as const
  );
  const hasCorpusDetails = corpusDetails.some(([, value]) => value !== null);
  const optionalDetails = OPTIONAL_DETAILS.map(
    ([key, label]) => [label, formatFieldValue(metadata?.[key])] as const
  ).filter(([, value]) => value !== NO_VALUE);
  const provenance = Object.entries(metadata ?? {}).filter(
    ([key]) => ![...CORPUS_DETAILS, ...OPTIONAL_DETAILS].some(([shownKey]) => shownKey === key)
  );
  const detailItemClassName = 'min-w-0 max-w-full';
  const detailLabelClassName = 'min-w-0 max-w-full break-words text-muted-foreground';
  const detailValueClassName =
    'mt-0.5 min-w-0 max-w-full break-words [overflow-wrap:anywhere] font-medium';
  const runTimeZone = resolveTimeZone(run.timezone);
  const showViewerTime = runTimeZone !== null && !runTimeZone.isLocal;
  const runTimes = [
    ['Start time', run.run_start_ts_utc],
    ['End time', run.run_end_ts_utc],
  ] as const;

  return (
    <div className="space-y-6">
      {run.description && (
        <Card>
          <CardHeader>
            <CardTitle>Description</CardTitle>
          </CardHeader>
          <CardContent>
            <p className="break-words text-sm text-muted-foreground [overflow-wrap:anywhere]">
              {run.description}
            </p>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Details</CardTitle>
        </CardHeader>
        <CardContent>
          <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-3 text-sm">
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>Status</dt>
              <dd className="mt-0.5">
                <StatusBadge status={run.status} />
              </dd>
            </div>
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>Timezone</dt>
              <dd className={detailValueClassName}>{run.timezone ?? '--'}</dd>
            </div>
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>Organism</dt>
              <dd className={detailValueClassName}>
                {run.organism ? <i>{run.organism.scientific_name}</i> : '--'}
              </dd>
            </div>
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>Strain</dt>
              <dd className={detailValueClassName}>{run.strain ?? '--'}</dd>
            </div>
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>Operation mode</dt>
              <dd className={detailValueClassName}>
                {modeLabel ?? run.operation_mode ?? 'Not declared'}
              </dd>
            </div>
            {runTimes.map(([label, timestamp]) => (
              <div key={label} className={detailItemClassName}>
                <dt className={detailLabelClassName}>{label}</dt>
                <dd
                  className={detailValueClassName}
                  title={showViewerTime ? undefined : timestampTitle(timestamp)}
                >
                  {runTimeZone
                    ? formatTimestampIn(timestamp, runTimeZone.timeZone)
                    : formatTimestamp(timestamp)}
                  {showViewerTime && timestamp && (
                    <span
                      className="block font-normal text-muted-foreground"
                      title={timestampTitle(timestamp)}
                    >
                      {formatTimestamp(timestamp)} (your time)
                    </span>
                  )}
                </dd>
              </div>
            ))}
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>Created</dt>
              <dd className={detailValueClassName} title={timestampTitle(run.created_at)}>
                {formatTimestamp(run.created_at)}
              </dd>
            </div>
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>Updated</dt>
              <dd className={detailValueClassName} title={timestampTitle(run.updated_at)}>
                {formatTimestamp(run.updated_at)}
              </dd>
            </div>
            {run.experiment_id && (
              <div className={detailItemClassName}>
                <dt className={detailLabelClassName}>Experiment</dt>
                <dd className={detailValueClassName}>
                  <ExperimentLink experimentId={run.experiment_id} />
                </dd>
              </div>
            )}
            {hasCorpusDetails &&
              corpusDetails.map(([label, value]) => (
                <div key={label} className={detailItemClassName}>
                  <dt className={detailLabelClassName}>{label}</dt>
                  <dd className={detailValueClassName}>{value ?? '--'}</dd>
                </div>
              ))}
            {optionalDetails.map(([label, value]) => (
              <div key={label} className={detailItemClassName}>
                <dt className={detailLabelClassName}>{label}</dt>
                <dd className={detailValueClassName}>{value}</dd>
              </div>
            ))}
            <LatestAnalysisSummary runId={run.id} />
          </dl>
        </CardContent>
      </Card>

      {provenance.length > 0 && (
        <Collapsible asChild open={provenanceOpen} onOpenChange={setProvenanceOpen}>
          <Card>
            <CardHeader>
              <CardTitle>
                <CollapsibleTrigger className="-ml-1 inline-flex min-h-8 items-center gap-1 rounded-sm px-1 outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50">
                  <IconChevronRight
                    aria-hidden="true"
                    className={cn('size-4 transition-transform', provenanceOpen && 'rotate-90')}
                  />
                  Provenance
                </CollapsibleTrigger>
              </CardTitle>
            </CardHeader>
            <CollapsibleContent asChild>
              <CardContent>
                <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-3 text-sm">
                  {provenance.map(([key, value]) => (
                    <div key={key} className={detailItemClassName}>
                      <dt className={`${detailLabelClassName} [overflow-wrap:anywhere]`}>
                        {humanizeCode(key)}
                      </dt>
                      <dd className={detailValueClassName}>{formatFieldValue(value)}</dd>
                    </div>
                  ))}
                </dl>
              </CardContent>
            </CollapsibleContent>
          </Card>
        </Collapsible>
      )}
    </div>
  );
}
