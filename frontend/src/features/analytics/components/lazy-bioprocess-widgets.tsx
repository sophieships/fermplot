'use client';

import dynamic from 'next/dynamic';
import { ChartSkeleton } from '../analytics-view-skeleton';

// ECharts was the bulk of the /analytics first load. `ssr: false` needs a client
// boundary, so this wrapper exists purely to own the dynamic() call.

export const LazyBioprocessRealtimeChart = dynamic(
  () => import('./bioprocess-realtime-chart').then((m) => m.BioprocessRealtimeChart),
  { ssr: false, loading: () => <ChartSkeleton /> }
);
