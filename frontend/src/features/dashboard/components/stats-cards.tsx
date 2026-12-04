'use client';

import { IconCircleCheck, IconRoute2, IconUpload } from '@tabler/icons-react';
import { Link, type LinkOptions } from '@tanstack/react-router';
import { LoadError } from '@/components/load-error';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import {
  STATS_WINDOW_DAYS,
  useDashboardStats,
} from '@/features/dashboard/hooks/use-dashboard-data';
import { formatCount } from '@/lib/format-number';

interface StatCardProps {
  title: string;
  value: number | undefined;
  link: LinkOptions;
  icon: React.ComponentType<{ className?: string }>;
  isLoading: boolean;
}

function StatCard({
  title,
  value,
  link,
  icon: Icon,
  isLoading,
}: StatCardProps): React.ReactElement {
  return (
    <Link {...link} className="block">
      <Card className="h-full transition-colors hover:border-primary">
        <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
          <CardTitle className="text-sm font-medium">{title}</CardTitle>
          <Icon className="h-4 w-4 text-muted-foreground" />
        </CardHeader>
        <CardContent>
          {isLoading ? (
            <Skeleton className="h-8 w-16" />
          ) : (
            <div className="text-2xl font-bold">{value == null ? '--' : formatCount(value)}</div>
          )}
        </CardContent>
      </Card>
    </Link>
  );
}

export function StatsCards(): React.ReactElement {
  const {
    runsTotal,
    completedRunsTotal,
    recentIngestionsTotal,
    isLoading,
    isError,
    error,
    refetch,
  } = useDashboardStats();

  if (isError) {
    return <LoadError error={error} onRetry={refetch} />;
  }

  const stats: Omit<StatCardProps, 'isLoading'>[] = [
    {
      title: 'Runs in workspace',
      value: runsTotal,
      link: { to: '/runs' },
      icon: IconRoute2,
    },
    {
      title: 'Completed runs',
      value: completedRunsTotal,
      link: { to: '/runs', search: { status: 'completed' } },
      icon: IconCircleCheck,
    },
    {
      title: `Ingestions, last ${STATS_WINDOW_DAYS} days`,
      value: recentIngestionsTotal,
      link: { to: '/upload' },
      icon: IconUpload,
    },
  ];

  return (
    <div className="grid gap-4 md:grid-cols-3">
      {stats.map((stat) => (
        <StatCard key={stat.title} {...stat} isLoading={isLoading} />
      ))}
    </div>
  );
}
