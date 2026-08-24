import { Suspense } from 'react';
import { PageContainer } from '@/components/page-container';
import AnalyticsView from '@/features/analytics/analytics-view';

export default function AnalyticsPage() {
  return (
    <Suspense
      fallback={
        <PageContainer>
          <div className="animate-pulse">
            <div className="h-8 bg-muted rounded w-1/3 mb-4" />
            <div className="h-4 bg-muted rounded w-2/3 mb-8" />
            <div className="h-64 bg-muted rounded mb-6" />
          </div>
        </PageContainer>
      }
    >
      <AnalyticsView />
    </Suspense>
  );
}
