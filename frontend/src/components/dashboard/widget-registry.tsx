'use client';

import dynamic from 'next/dynamic';
import { Skeleton } from '@/components/ui/skeleton';
import { QuickActions } from './quick-actions';
import { RecentActivity } from './recent-activity';
import { StatsCards } from './stats-cards';

// ECharts was 188 kB of the dashboard first load until this went dynamic.
const UsageChart = dynamic(() => import('./usage-chart').then((m) => m.UsageChart), {
  ssr: false,
  loading: () => <Skeleton className="h-[478px] w-full" />,
});

export type WidgetId = 'stats' | 'quick_actions' | 'usage_chart' | 'recent_activity';

export type WidgetWidth = 'full' | 'half';

export interface WidgetConfig {
  id: WidgetId;
  component: React.ComponentType;
  title: string;
  width: WidgetWidth;
}

/**
 * Widths for the wrapping flex row on the dashboard. Every class grows, so the last line
 * fills the row whatever order the widgets are in; a fixed column grid left holes there.
 */
export const WIDGET_WIDTH_CLASS: Record<WidgetWidth, string> = {
  full: 'grow basis-full',
  half: 'grow basis-full lg:basis-[calc(50%_-_0.5rem)]',
};

export const WIDGET_REGISTRY: Record<WidgetId, WidgetConfig> = {
  stats: {
    id: 'stats',
    component: StatsCards,
    title: 'Key metrics',
    width: 'full',
  },
  usage_chart: {
    id: 'usage_chart',
    component: UsageChart,
    title: 'System usage',
    width: 'half',
  },
  recent_activity: {
    id: 'recent_activity',
    component: RecentActivity,
    title: 'Recent activity',
    width: 'half',
  },
  quick_actions: {
    id: 'quick_actions',
    component: QuickActions,
    title: 'Quick actions',
    width: 'half',
  },
};

export const DEFAULT_LAYOUT: WidgetId[] = [
  'stats',
  'usage_chart',
  'recent_activity',
  'quick_actions',
];
