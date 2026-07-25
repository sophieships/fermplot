'use client';

import dynamic from 'next/dynamic';
import { ChartSkeleton, GridSkeleton } from '../analytics-view-skeleton';

// ag-grid and ECharts are ~500 kB of the /analytics first load between them.
// `ssr: false` needs a client boundary, so these wrappers exist purely to own the
// dynamic() calls; the server component keeps fetching and passes data down as props.

export const LazyBioprocessGrid = dynamic(
  () => import('./bioprocess-grid').then((m) => m.BioprocessGrid),
  { ssr: false, loading: () => <GridSkeleton /> }
);

export const LazyBioprocessChart = dynamic(
  () => import('./bioprocess-chart-echarts').then((m) => m.Chart),
  { ssr: false, loading: () => <ChartSkeleton /> }
);

export const LazyBioprocessRealtimeChart = dynamic(
  () => import('./bioprocess-realtime-chart').then((m) => m.BioprocessRealtimeChart),
  { ssr: false, loading: () => <ChartSkeleton /> }
);
