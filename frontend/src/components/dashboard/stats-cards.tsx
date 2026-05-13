import { IconChartLine, IconDatabase, IconRoute2, IconUpload } from '@tabler/icons-react';

import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';

interface StatCardProps {
  title: string;
  value: string;
  description: string;
  icon: React.ComponentType<{ className?: string }>;
}

const STATS: StatCardProps[] = [
  {
    title: 'Upload Flow',
    value: 'Live',
    description: 'CSV ingestion and run attach',
    icon: IconUpload,
  },
  {
    title: 'Runs',
    value: 'Live',
    description: 'List, detail, data, and events',
    icon: IconRoute2,
  },
  {
    title: 'Comparison',
    value: 'Live',
    description: 'Sparse run comparison',
    icon: IconChartLine,
  },
  {
    title: 'Metric Library',
    value: 'Live',
    description: 'Metric identity and review',
    icon: IconDatabase,
  },
];

function StatCard({ title, value, description, icon: Icon }: StatCardProps): React.ReactElement {
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
        <CardTitle className="text-sm font-medium">{title}</CardTitle>
        <Icon className="h-4 w-4 text-muted-foreground" />
      </CardHeader>
      <CardContent>
        <div className="text-2xl font-bold">{value}</div>
        <p className="text-xs text-muted-foreground">{description}</p>
      </CardContent>
    </Card>
  );
}

export function StatsCards(): React.ReactElement {
  return (
    <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
      {STATS.map((stat) => (
        <StatCard key={stat.title} {...stat} />
      ))}
    </div>
  );
}
