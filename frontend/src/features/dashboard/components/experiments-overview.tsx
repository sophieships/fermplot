'use client';

import { Link } from '@tanstack/react-router';
import { Button } from '@/components/ui/button';
import { Card, CardAction, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { useDashboardExperiments } from '@/features/dashboard/hooks/use-dashboard-data';
import { ExperimentStatusBadge } from '@/features/experiments/components/experiment-status-badge';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatCount } from '@/lib/format-number';
import { formatDate } from '@/lib/format-timestamp';

function runCount(count: number): string {
  return count === 1 ? '1 run' : `${formatCount(count)} runs`;
}

export function ExperimentsOverview(): React.ReactElement {
  const { experiments, activeTotal, isLoading, isError, error, refetch } =
    useDashboardExperiments();

  let body: React.ReactNode;
  if (isError) {
    body = (
      <div className="space-y-3">
        <p className="text-sm font-medium">Experiments could not load.</p>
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
          <Skeleton key={row} className="h-9 w-full" />
        ))}
      </div>
    );
  } else if (experiments.length === 0) {
    body = (
      <div className="flex items-center justify-between gap-4">
        <p className="text-sm text-muted-foreground">No experiments yet</p>
        <Button asChild variant="outline" size="sm">
          <Link to="/experiments">Create an experiment</Link>
        </Button>
      </div>
    );
  } else {
    body = (
      <ul className="-mx-2">
        {experiments.map((experiment) => (
          <li key={experiment.id}>
            <Link
              to="/experiments/$id"
              params={{ id: experiment.id }}
              className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-0.5 rounded-md px-2 py-2 text-sm hover:bg-accent focus-visible:bg-accent sm:grid-cols-[minmax(0,1fr)_6rem_5rem_10rem]"
            >
              <span className="min-w-0">
                <span className="block truncate font-medium">{experiment.name}</span>
                {experiment.program ? (
                  <span className="block truncate text-muted-foreground">{experiment.program}</span>
                ) : null}
              </span>
              <ExperimentStatusBadge status={experiment.status} className="justify-self-start" />
              <span className="hidden tabular-nums text-muted-foreground sm:block">
                {runCount(experiment.run_count)}
              </span>
              <span className="hidden tabular-nums text-muted-foreground sm:block">
                {experiment.started_at
                  ? `Started ${formatDate(experiment.started_at)}`
                  : `Created ${formatDate(experiment.created_at)}`}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          Experiments
          {activeTotal ? (
            <span className="ml-2 text-sm font-normal text-muted-foreground">
              {formatCount(activeTotal)} active
            </span>
          ) : null}
        </CardTitle>
        <CardAction>
          <Button asChild variant="ghost" size="sm">
            <Link to="/experiments">All experiments</Link>
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}
