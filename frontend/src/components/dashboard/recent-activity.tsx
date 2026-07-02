import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

interface ActivityItem {
  name: string;
  initials: string;
  action: string;
  time: string;
}

const ACTIVITIES: ActivityItem[] = [
  {
    name: 'Olivia Martin',
    initials: 'OM',
    action: 'uploaded new bioprocess data for Run #1024',
    time: '2m ago',
  },
  {
    name: 'Jackson Lee',
    initials: 'JL',
    action: 'reviewed run data quality',
    time: '1h ago',
  },
  {
    name: 'Isabella Nguyen',
    initials: 'IN',
    action: 'confirmed metric mappings',
    time: '3h ago',
  },
  {
    name: 'William Kim',
    initials: 'WK',
    action: 'compared sparse run measurements',
    time: '5h ago',
  },
];

function ActivityRow({ name, initials, action, time }: ActivityItem): React.ReactElement {
  return (
    <div className="flex items-center">
      <Avatar className="h-9 w-9">
        <AvatarFallback>{initials}</AvatarFallback>
      </Avatar>
      <div className="ml-4 space-y-1">
        <p className="text-sm font-medium leading-none">{name}</p>
        <p className="text-sm text-muted-foreground">{action}</p>
      </div>
      <div className="ml-auto font-medium text-sm text-muted-foreground">{time}</div>
    </div>
  );
}

export function RecentActivity(): React.ReactElement {
  return (
    <Card className="col-span-full lg:col-span-3">
      <CardHeader>
        <CardTitle>Sample Activity</CardTitle>
        <CardDescription>
          Illustrative activity until audit-backed dashboard feeds are promoted
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="space-y-8">
          {ACTIVITIES.map((activity) => (
            <ActivityRow key={`${activity.name}-${activity.time}`} {...activity} />
          ))}
        </div>
      </CardContent>
    </Card>
  );
}
