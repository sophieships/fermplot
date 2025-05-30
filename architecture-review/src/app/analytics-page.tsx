import { Suspense } from 'react';
import AnalyticsView from "@/features/analytics/analytics-view";
import { AnalyticsViewSkeleton } from '@/features/analytics/analytics-view-skeleton';

export default async function AnalyticsPage() {
  return (
      <AnalyticsView />
  );
}