'use client';

import { IconActivity, IconChartLine, IconRoute2 } from '@tabler/icons-react';
import { Link, linkOptions } from '@tanstack/react-router';
import { Button } from '@/components/ui/button';
import { Card, CardAction, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { useDashboardActivity } from '@/features/dashboard/hooks/use-dashboard-data';
import type { ActivityEvent } from '@/lib/api/endpoints/activity';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatCount } from '@/lib/format-number';
import { formatZonelessTimestamp, localZoneName } from '@/lib/format-timestamp';
import { humanizeCode } from '@/lib/status';

const KIND_ICONS = {
  runs: IconRoute2,
  analyses: IconChartLine,
} as const;

function describe(event: ActivityEvent): { title: string; detail: string | null } {
  if (event.kind === 'runs') {
    return event.count === 1
      ? { title: 'Run added', detail: event.label }
      : { title: `${formatCount(event.count)} runs added`, detail: null };
  }
  if (event.kind === 'analyses') {
    return event.count === 1
      ? { title: 'Analysis run', detail: event.label ? humanizeCode(event.label) : null }
      : { title: `${formatCount(event.count)} analyses run`, detail: null };
  }
  return { title: 'Workspace activity', detail: event.label };
}

function eventLink(event: ActivityEvent) {
  if (event.run_id) return linkOptions({ to: '/runs/$id', params: { id: event.run_id } });
  return event.kind === 'runs' ? linkOptions({ to: '/runs' }) : null;
}

function ActivityRow({ event }: { event: ActivityEvent }): React.ReactElement {
  const Icon = Object.hasOwn(KIND_ICONS, event.kind) ? KIND_ICONS[event.kind] : IconActivity;
  const { title, detail } = describe(event);
  const link = eventLink(event);
  const row = (
    <div className="flex items-center gap-3 px-2 py-1.5">
      <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
      <p className="min-w-0 truncate text-sm">
        <span className="font-medium">{title}</span>
        {detail ? <span className="text-muted-foreground"> · {detail}</span> : null}
      </p>
      <time
        className="ml-auto shrink-0 text-sm tabular-nums text-muted-foreground"
        dateTime={event.latest_at}
      >
        {formatZonelessTimestamp(event.latest_at)}
      </time>
    </div>
  );

  return link ? (
    <Link {...link} className="block rounded-md hover:bg-accent focus-visible:bg-accent">
      {row}
    </Link>
  ) : (
    row
  );
}

export function RecentActivity(): React.ReactElement {
  const { events, isLoading, isError, error, refetch } = useDashboardActivity();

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
      <div className="space-y-2">
        {['first', 'second', 'third'].map((row) => (
          <Skeleton key={row} className="h-8 w-full" />
        ))}
      </div>
    );
  } else if (events.length === 0) {
    body = <p className="text-sm text-muted-foreground">No activity yet</p>;
  } else {
    body = (
      <ul className="-mx-2 space-y-1">
        {events.map((event) => (
          <li key={`${event.kind}:${event.latest_at}`}>
            <ActivityRow event={event} />
          </li>
        ))}
      </ul>
    );
  }

  return (
    <Card className="h-full">
      <CardHeader>
        <CardTitle>Recent activity</CardTitle>
        {events.length > 0 ? (
          <CardAction className="text-sm text-muted-foreground">
            Local time ({localZoneName()})
          </CardAction>
        ) : null}
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}
