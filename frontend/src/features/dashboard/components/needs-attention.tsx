'use client';

import { IconAlertTriangle, IconFileAlert } from '@tabler/icons-react';
import { Link, type LinkOptions } from '@tanstack/react-router';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { useNeedsAttention } from '@/features/dashboard/hooks/use-dashboard-data';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatCount } from '@/lib/format-number';

interface AttentionRow {
  id: string;
  runId: string;
  title: string;
  detail: string | null;
}

function pointCount(count: number, label: string): string {
  return `${formatCount(count)} ${label} ${count === 1 ? 'point' : 'points'}`;
}

function flagSummary(quality: { suspect: number; bad: number } | null): string | null {
  if (!quality) return null;
  const parts = [
    quality.suspect > 0 ? pointCount(quality.suspect, 'suspect') : null,
    quality.bad > 0 ? pointCount(quality.bad, 'bad') : null,
  ].filter((part): part is string => part !== null);
  return parts.length > 0 ? parts.join(', ') : null;
}

function AttentionSection({
  heading,
  icon: Icon,
  total,
  rows,
  more,
}: {
  heading: string;
  icon: React.ComponentType<{ className?: string }>;
  total: number;
  rows: AttentionRow[];
  more: LinkOptions;
}): React.ReactElement {
  const hidden = total - rows.length;
  return (
    <section className="space-y-1">
      <h3 className="flex items-center gap-2 text-sm font-medium">
        <Icon className="h-4 w-4 text-destructive" />
        {heading}
        <span className="tabular-nums text-muted-foreground">{formatCount(total)}</span>
      </h3>
      <ul className="-mx-2">
        {rows.map((row) => (
          <li key={row.id}>
            <Link
              to="/runs/$id"
              params={{ id: row.runId }}
              className="flex items-baseline gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-accent focus-visible:bg-accent"
            >
              <span className="min-w-0 truncate">{row.title}</span>
              {row.detail ? (
                <span className="ml-auto shrink-0 text-muted-foreground">{row.detail}</span>
              ) : null}
            </Link>
          </li>
        ))}
      </ul>
      {hidden > 0 ? (
        <Link {...more} className="text-sm text-primary underline-offset-4 hover:underline">
          {formatCount(hidden)} more
        </Link>
      ) : null}
    </section>
  );
}

export function NeedsAttention(): React.ReactElement {
  const {
    failedIngestions,
    failedTotal,
    flaggedRuns,
    flaggedTotal,
    isLoading,
    isError,
    error,
    refetch,
  } = useNeedsAttention();

  let body: React.ReactNode;
  if (isError) {
    body = (
      <div className="space-y-3">
        <p className="text-sm font-medium">Runs needing attention could not load.</p>
        <p className="text-sm text-muted-foreground">{getApiErrorMessage(error)}</p>
        <Button variant="outline" size="sm" onClick={refetch}>
          Try again
        </Button>
      </div>
    );
  } else if (isLoading) {
    body = (
      <div className="space-y-2">
        {['first', 'second'].map((row) => (
          <Skeleton key={row} className="h-8 w-full" />
        ))}
      </div>
    );
  } else if (failedTotal === 0 && flaggedTotal === 0) {
    body = <p className="text-sm text-muted-foreground">No failed ingestions or flagged runs</p>;
  } else {
    body = (
      <div className="space-y-4">
        {failedTotal > 0 ? (
          <AttentionSection
            heading="Failed ingestions"
            icon={IconFileAlert}
            total={failedTotal}
            more={{ to: '/data-library' }}
            rows={failedIngestions.map((job) => ({
              id: job.id,
              runId: job.run_id,
              // `||`, not `??`: the schema allows an empty filename.
              title: job.filename || job.run_name,
              detail: job.filename ? job.run_name : null,
            }))}
          />
        ) : null}
        {flaggedTotal > 0 ? (
          <AttentionSection
            heading="Flagged runs"
            icon={IconAlertTriangle}
            total={flaggedTotal}
            more={{ to: '/runs', search: { flagged: 'true' } }}
            rows={flaggedRuns.map((run) => ({
              id: run.id,
              runId: run.id,
              title: run.name,
              detail: flagSummary(run.quality),
            }))}
          />
        ) : null}
      </div>
    );
  }

  return (
    <Card className="h-full">
      <CardHeader>
        <CardTitle>Needs attention</CardTitle>
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}
