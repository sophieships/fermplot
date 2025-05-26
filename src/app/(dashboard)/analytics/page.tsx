import { Suspense } from 'react';
import AnalyticsView from "@/features/analytics/analytics-view";
import { AnalyticsViewSkeleton } from '@/features/analytics/analytics-view-skeleton';

export default function AnalyticsPage() {
  return (
    <Suspense fallback={<AnalyticsViewSkeleton />}>
      <AnalyticsView />
    </Suspense>
  );
}