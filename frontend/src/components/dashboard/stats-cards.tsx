'use client';

import { IconCircleCheck, IconRoute2, IconUpload } from '@tabler/icons-react';
import Link from 'next/link';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import {
  STATS_WINDOW_DAYS,
  useDashboardStats,
} from '@/features/dashboard/hooks/use-dashboard-data';
import { getApiErrorMessage } from '@/lib/error-utils';

interface StatCardProps {
  title: string;
  value: number | undefined;
  description: string;
  href: string;
  icon: React.ComponentType<{ className?: string }>;
  isLoading: boolean;
}

function StatCard({
  title,
  value,
  description,
  href,
  icon: Icon,
  isLoading,
}: StatCardProps): React.ReactElement {
  return (
    <Link href={href} className="block">
      <Card className="h-full transition-colors hover:border-primary">
        <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
          <CardTitle className="text-sm font-medium">{title}</CardTitle>
          <Icon className="h-4 w-4 text-muted-foreground" />
        </CardHeader>
        <CardContent>
          {isLoading ? (
            <Skeleton className="h-8 w-16" />
          ) : (
            <div className="text-2xl font-bold">{value?.toLocaleString() ?? '--'}</div>
          )}
          <p className="text-xs text-muted-foreground">{description}</p>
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
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-sm font-medium">Workspace stats unavailable</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center gap-4">
          <p className="text-sm text-muted-foreground">{getApiErrorMessage(error)}</p>
          <Button variant="outline" size="sm" onClick={refetch}>
            Try again
          </Button>
        </CardContent>
      </Card>
    );
  }

  const stats: Omit<StatCardProps, 'isLoading'>[] = [
    {
      title: 'Runs in workspace',
      value: runsTotal,
      description: 'Every run you can see here',
      href: '/runs',
      icon: IconRoute2,
    },
    {
      title: 'Completed runs',
      value: completedRunsTotal,
      description: 'Runs that finished',
      href: '/runs?status=completed',
      icon: IconCircleCheck,
    },
    {
      title: `Ingestions, last ${STATS_WINDOW_DAYS} days`,
      value: recentIngestionsTotal,
      description: 'CSV uploads processed',
      href: '/upload',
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
