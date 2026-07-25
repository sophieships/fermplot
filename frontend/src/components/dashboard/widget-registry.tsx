'use client';

import dynamic from 'next/dynamic';
import { Skeleton } from '@/components/ui/skeleton';
import { QuickActions } from './quick-actions';
import { RecentActivity } from './recent-activity';
import { StatsCards } from './stats-cards';

// ECharts is ~210 kB of the dashboard first load; keep it out of the route entry.
const UsageChart = dynamic(() => import('./usage-chart').then((m) => m.UsageChart), {
  ssr: false,
  loading: () => <Skeleton className="col-span-full lg:col-span-4 h-[478px]" />,
});

export type WidgetId = 'stats' | 'quick_actions' | 'usage_chart' | 'recent_activity';

export interface WidgetConfig {
  id: WidgetId;
  component: React.ComponentType;
  title: string;
  defaultColSpan: string; // e.g., "col-span-full lg:col-span-2"
}

export const WIDGET_REGISTRY: Record<WidgetId, WidgetConfig> = {
  stats: {
    id: 'stats',
    component: StatsCards,
    title: 'Key Metrics',
    defaultColSpan: 'col-span-full',
  },
  usage_chart: {
    id: 'usage_chart',
    component: UsageChart,
    title: 'System Usage',
    defaultColSpan: 'col-span-full lg:col-span-4',
  },
  recent_activity: {
    id: 'recent_activity',
    component: RecentActivity,
    title: 'Recent Activity',
    defaultColSpan: 'col-span-full lg:col-span-3',
  },
  quick_actions: {
    id: 'quick_actions',
    component: QuickActions,
    title: 'Quick Actions',
    defaultColSpan: 'col-span-full lg:col-span-2',
  },
};

export const DEFAULT_LAYOUT: WidgetId[] = [
  'stats',
  'usage_chart',
  'recent_activity',
  'quick_actions',
];
