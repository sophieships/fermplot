import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

interface ActivityItem {
  name: string;
  initials: string;
  avatar: string;
  action: string;
  time: string;
}

const ACTIVITIES: ActivityItem[] = [
  {
    name: 'Olivia Martin',
    initials: 'OM',
    avatar: '/avatars/01.png',
    action: 'uploaded new bioprocess data for Run #1024',
    time: '2m ago',
  },
  {
    name: 'Jackson Lee',
    initials: 'JL',
    avatar: '/avatars/02.png',
    action: 'started a new fermentation run (Protocol A)',
    time: '1h ago',
  },
  {
    name: 'Isabella Nguyen',
    initials: 'IN',
    avatar: '/avatars/03.png',
    action: 'exported batch report for Project X',
    time: '3h ago',
  },
  {
    name: 'William Kim',
    initials: 'WK',
    avatar: '/avatars/04.png',
    action: 'calibrated pH sensors for Bioreactor 3',
    time: '5h ago',
  },
];

function ActivityRow({ name, initials, avatar, action, time }: ActivityItem): React.ReactElement {
  return (
    <div className="flex items-center">
      <Avatar className="h-9 w-9">
        <AvatarImage src={avatar} alt="Avatar" />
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
        <CardTitle>Recent Activity</CardTitle>
        <CardDescription>Latest actions performed in the system</CardDescription>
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
