import { IconGitCompare } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { FacetBreakdown } from '@/features/analytics/components/facet-breakdown';
import { RecentAnalyses } from '@/features/analytics/components/recent-analyses';
import { StatsCards } from '@/features/dashboard/components/stats-cards';
import { Link } from '@/lib/navigation';

export function AnalyticsSummary(): React.ReactElement {
  return (
    <div className="space-y-8">
      <StatsCards />
      <RecentAnalyses />
      <FacetBreakdown />

      <Card>
        <CardHeader>
          <CardTitle>Compare runs</CardTitle>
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
