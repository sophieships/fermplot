'use client';

import Link from 'next/link';
import type * as React from 'react';
import { StatusBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { ExperimentLink } from '@/features/runs/components/experiment-link';
import {
  ANALYSIS_READ_DENIED,
  analysisErrorMessage,
  useRunAnalysisRuns,
} from '@/features/runs/hooks/use-run-analysis';
import { formatRunTimestamp } from '@/features/runs/lib/run-utils';
import type { RunDetail } from '@/lib/validation/runs.schema';

/** The newest analysis run's state, and the way into the tab that details it. */
function LatestAnalysisSummary({ runId }: { runId: string }) {
  // limit 1: every listed run carries its whole nested `results` tree, and this line reads one
  // row. The tab asks for a page of them under its own key.
  const { data, isPending, isError, error } = useRunAnalysisRuns(runId, 1);
  // The endpoint orders analysis runs created_at desc, so the newest is the first row.
  const latest = data?.analysis_runs[0];
  const warningCount = latest?.warnings?.length ?? 0;

  let summary: React.ReactNode;
  if (isPending) {
    summary = <Skeleton className="mt-0.5 h-4 w-48" />;
  } else if (isError) {
    // Named rather than hidden: an empty line here would read as "this run has no analysis".
    // The reason is rendered, not hidden in a `title`: a title never appears on touch or
    // keyboard focus, and cannot be copied into a bug report. "Open Analysis" is the retry
    // path — the tab has a real error card with a Try again button.
    summary = (
      <span className="min-w-0 break-words text-muted-foreground">
        Could not load — {analysisErrorMessage(error, ANALYSIS_READ_DENIED)}
      </span>
    );
  } else if (!latest) {
    summary = <span className="text-muted-foreground">No analysis yet</span>;
  } else {
    summary = (
      <span>
        {latest.analysis_type} &middot; {latest.status} &middot;{' '}
        {formatRunTimestamp(latest.created_at)}
        {/* A run whose measurement types map to no analysis role still completes and produces
            nothing, so "completed" alone would read as a clean bill of health. */}
        {warningCount > 0 && ` · ${warningCount} ${warningCount === 1 ? 'warning' : 'warnings'}`}
      </span>
    );
  }

  return (
    <div className="min-w-0 max-w-full sm:col-span-2" data-testid="latest-analysis-summary">
      <dt className="min-w-0 max-w-full break-words text-muted-foreground">Latest analysis</dt>
      <dd className="mt-0.5 flex min-w-0 max-w-full flex-wrap items-center gap-2 break-words text-sm font-medium">
        {summary}
        {/* A link, not a button: the tab has a URL now, so this is navigation — middle-click,
            copy and open-in-new-tab all work. */}
        <Button asChild variant="link" size="sm" className="h-auto p-0">
          <Link href={`/runs/${runId}?tab=analysis`} data-testid="open-analysis-tab">
            Open Analysis
          </Link>
        </Button>
      </dd>
    </div>
  );
}

/**
 * The corpus facets, and what Details calls each one.
 *
 * They are the same fields the runs table shows as columns and filters by, but the detail
 * response carries them only inside `run_metadata` -- so the Overview used to leave them
 * to the raw Metadata dump at the bottom of the tab, where `scale_l` sat unlabelled among
 * ingestion bookkeeping (#539). Promoted here and removed from that dump, so neither
 * card repeats the other.
 */
export const CORPUS_DETAILS = [
  ['program', 'Program'],
  ['site', 'Site'],
  ['scale_l', 'Scale (L)'],
  ['organism', 'Organism'],
  ['product', 'Product'],
  ['campaign', 'Campaign'],
] as const;

/**
 * One corpus field as text, or null when the run does not carry it.
 *
 * `run_metadata` is an untyped JSON column, so a value is whatever the ingest wrote:
 * anything that is not a non-blank string or a finite number is treated as absent rather
 * than stringified into `[object Object]` or `NaN`.
 */
export function corpusValue(metadata: Record<string, unknown> | null | undefined, key: string) {
  const value = metadata?.[key];
  if (typeof value === 'string') return value.trim() || null;
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  return null;
}

export function OverviewTab({ run }: { run: RunDetail }) {
  const metadata = run.run_metadata;
  // QA and hand-uploaded runs carry none of these; the block stays off their Overview
  // entirely rather than printing six dashes, and dashes only the gaps in a run that does
  // carry some of them.
  const corpusDetails = CORPUS_DETAILS.map(
    ([key, label]) => [label, corpusValue(metadata, key)] as const
  );
  const hasCorpusDetails = corpusDetails.some(([, value]) => value !== null);
  const otherMetadata = Object.entries(metadata ?? {}).filter(
    ([key]) => !CORPUS_DETAILS.some(([corpusKey]) => corpusKey === key)
  );
  const detailItemClassName = 'min-w-0 max-w-full';
  const detailLabelClassName = 'min-w-0 max-w-full break-words text-muted-foreground';
  const detailValueClassName =
    'mt-0.5 min-w-0 max-w-full break-words [overflow-wrap:anywhere] font-medium';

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
                <StatusBadge status={run.status} className="text-xs" />
              </dd>
            </div>
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>Timezone</dt>
              <dd className={detailValueClassName}>{run.timezone ?? '--'}</dd>
            </div>
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>Start Time</dt>
              <dd className={detailValueClassName}>{formatRunTimestamp(run.run_start_ts_utc)}</dd>
            </div>
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>End Time</dt>
              <dd className={detailValueClassName}>{formatRunTimestamp(run.run_end_ts_utc)}</dd>
            </div>
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>Created</dt>
              <dd className={detailValueClassName}>{formatRunTimestamp(run.created_at)}</dd>
            </div>
            <div className={detailItemClassName}>
              <dt className={detailLabelClassName}>Updated</dt>
              <dd className={detailValueClassName}>{formatRunTimestamp(run.updated_at)}</dd>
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
            <LatestAnalysisSummary runId={run.id} />
          </dl>
        </CardContent>
      </Card>

      {otherMetadata.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Metadata</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-3 text-sm">
              {otherMetadata.map(([key, value]) => (
                <div key={key} className={detailItemClassName}>
                  <dt className={`${detailLabelClassName} [overflow-wrap:anywhere]`}>{key}</dt>
                  <dd className={detailValueClassName}>{String(value)}</dd>
                </div>
              ))}
            </dl>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
