import { Suspense } from 'react';
import AnalyticsView from '@/features/analytics/analytics-view';

export default function AnalyticsPage() {
  return (
    <Suspense
      fallback={
        <div className="container mx-auto p-6">
          <div className="animate-pulse">
            <div className="h-8 bg-muted rounded w-1/3 mb-4" />
            <div className="h-4 bg-muted rounded w-2/3 mb-8" />
            <div className="h-64 bg-muted rounded mb-6" />
          </div>
        </div>
      }
    >
      <AnalyticsView />
    </Suspense>
  );
}
