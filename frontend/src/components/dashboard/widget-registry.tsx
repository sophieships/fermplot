'use client';

import dynamic from 'next/dynamic';
import { Skeleton } from '@/components/ui/skeleton';
import { QuickActions } from './quick-actions';
import { RecentActivity } from './recent-activity';
import { StatsCards } from './stats-cards';

// ECharts was 188 kB of the dashboard first load until this went dynamic.
const UsageChart = dynamic(() => import('./usage-chart').then((m) => m.UsageChart), {
  ssr: false,
  // 350px of chart plus the card chrome around it, measured rather than derived.
  loading: () => <Skeleton className="h-[478px] w-full" />,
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
