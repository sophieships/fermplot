import { IconActivity, IconDatabase, IconFlask2, IconFolder } from '@tabler/icons-react';

import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';

interface StatCardProps {
  title: string;
  value: string;
  description: string;
  icon: React.ComponentType<{ className?: string }>;
}

const STATS: StatCardProps[] = [
  {
    title: 'Active Projects',
    value: '12',
    description: '+2 from last month',
    icon: IconFolder,
  },
  {
    title: 'Total Runs',
    value: '145',
    description: '+18% from last month',
    icon: IconFlask2,
  },
  {
    title: 'System Status',
    value: 'Healthy',
    description: 'All systems operational',
    icon: IconActivity,
  },
  {
    title: 'Storage Used',
    value: '45%',
    description: '+2% since last week',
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
