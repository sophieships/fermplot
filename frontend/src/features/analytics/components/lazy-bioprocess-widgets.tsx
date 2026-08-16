'use client';

import dynamic from 'next/dynamic';
import { ChartSkeleton } from '../analytics-view-skeleton';

// ECharts is heavy and `ssr: false` needs a client boundary, so this wrapper exists purely
// to own the dynamic() call. Since #469 its only caller sits behind `?file=`, so ECharts is
// off the default /analytics first load entirely.

export const LazyBioprocessRealtimeChart = dynamic(
  () => import('./bioprocess-realtime-chart').then((m) => m.BioprocessRealtimeChart),
  { ssr: false, loading: () => <ChartSkeleton /> }
);
