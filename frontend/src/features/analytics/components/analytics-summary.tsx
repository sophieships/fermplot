'use client';

import { IconGitCompare } from '@tabler/icons-react';
import Link from 'next/link';

import { StatsCards } from '@/components/dashboard/stats-cards';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { FacetBreakdown } from '@/features/analytics/components/facet-breakdown';
import { RecentAnalyses } from '@/features/analytics/components/recent-analyses';

/** Everything /analytics shows about the active workspace itself. */
export function AnalyticsSummary(): React.ReactElement {
  return (
    <div className="space-y-8">
      <StatsCards />
      <RecentAnalyses />
      <FacetBreakdown />

      <Card>
        <CardHeader>
          <CardTitle>Compare runs</CardTitle>
          <CardDescription>
            Put several runs on one set of axes to see how their metrics line up
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Button asChild>
            <Link href="/analytics/compare">
              <IconGitCompare className="h-4 w-4" />
              Compare runs
            </Link>
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}
