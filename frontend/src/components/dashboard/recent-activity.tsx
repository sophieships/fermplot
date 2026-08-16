'use client';

import { IconChartLine, IconRoute2, IconUpload } from '@tabler/icons-react';
import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { useDashboardActivity } from '@/features/dashboard/hooks/use-dashboard-data';
import { getApiErrorMessage } from '@/lib/error-utils';
import type { AnalysisRunListItem } from '@/lib/validation/analysis.schema';
import type { IngestionJobListItem } from '@/lib/validation/ingestion.schema';
import type { RunSummary } from '@/lib/validation/runs.schema';

const MAX_ITEMS = 10;

const KIND_ICONS = {
  run: IconRoute2,
  ingestion: IconUpload,
  analysis: IconChartLine,
} as const;

interface ActivityItem {
  key: string;
  kind: keyof typeof KIND_ICONS;
  timestamp: string;
  title: string;
  subtitle: string;
  href: string | null;
}

interface ActivitySources {
  runs: RunSummary[];
  ingestions: IngestionJobListItem[];
  analysisRuns: AnalysisRunListItem[];
}

function mergeActivity({ runs, ingestions, analysisRuns }: ActivitySources): ActivityItem[] {
  const items: ActivityItem[] = [
    ...runs.map((run) => ({
      key: `run:${run.id}`,
      kind: 'run' as const,
      timestamp: run.created_at,
      title: 'Run created',
      subtitle: run.name,
      href: `/runs/${run.id}`,
    })),
    ...ingestions.map((job) => ({
      key: `ingestion:${job.id}`,
      kind: 'ingestion' as const,
      timestamp: job.created_at,
      title: `Ingestion ${job.status}`,
      // No filename when the source is not a CSV upload, or when its file was cleared. Empty
      // counts as absent: the schema no longer rejects an empty string for either field.
      subtitle: job.filename || job.run_name,
      href: `/runs/${job.run_id}`,
    })),
    ...analysisRuns.map((analysisRun) => ({
      key: `analysis:${analysisRun.id}`,
      kind: 'analysis' as const,
      timestamp: analysisRun.created_at,
      title: `Analysis ${analysisRun.status}`,
      subtitle: analysisRun.created_by
        ? `${analysisRun.analysis_type} · ${analysisRun.created_by}`
        : analysisRun.analysis_type,
      href: analysisRun.run_id ? `/runs/${analysisRun.run_id}` : null,
    })),
  ];

  return items
    .sort((left, right) => Date.parse(right.timestamp) - Date.parse(left.timestamp))
    .slice(0, MAX_ITEMS);
}

function ActivityRow({ kind, timestamp, title, subtitle, href }: ActivityItem): React.ReactElement {
  const Icon = KIND_ICONS[kind];
  const row = (
    <div className="flex items-center gap-4">
      <Icon className="h-5 w-5 shrink-0 text-muted-foreground" />
      <div className="min-w-0 space-y-1">
        <p className="text-sm font-medium leading-none">{title}</p>
        <p className="truncate text-sm text-muted-foreground">{subtitle}</p>
      </div>
      <time className="ml-auto shrink-0 text-sm text-muted-foreground" dateTime={timestamp}>
        {new Date(timestamp).toLocaleString()}
      </time>
    </div>
  );

  return href ? (
    <Link href={href} className="block rounded-md hover:bg-accent">
      {row}
    </Link>
  ) : (
    row
  );
}

export function RecentActivity(): React.ReactElement {
  const { runs, ingestions, analysisRuns, isLoading, isError, error, refetch } =
    useDashboardActivity();

  let body: React.ReactNode;
  if (isError) {
    body = (
      <div className="space-y-3">
        <p className="text-sm font-medium">Recent activity could not load.</p>
        <p className="text-sm text-muted-foreground">{getApiErrorMessage(error)}</p>
        <Button variant="outline" size="sm" onClick={refetch}>
          Try again
        </Button>
      </div>
    );
  } else if (isLoading) {
    body = (
      <div className="space-y-6">
        {['first', 'second', 'third'].map((row) => (
          <Skeleton key={row} className="h-9 w-full" />
        ))}
      </div>
    );
  } else {
    const items = mergeActivity({ runs, ingestions, analysisRuns });
    body =
      items.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No activity yet — upload a CSV to get started
        </p>
      ) : (
        <ul className="space-y-6">
          {items.map((item) => (
            <li key={item.key}>
              <ActivityRow {...item} />
            </li>
          ))}
        </ul>
      );
  }

  return (
    <Card className="col-span-full lg:col-span-3">
      <CardHeader>
        <CardTitle>Recent activity</CardTitle>
        <CardDescription>Newest runs, ingestions, and analysis runs</CardDescription>
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}
