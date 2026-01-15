import { Badge } from '@/components/ui/badge';
import { fetchBioprocessGridData } from '@/features/analytics/lib/data';

function getStatusColor(status: string): string {
  switch (status) {
    case 'Completed':
      return 'bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-300';
    case 'In Progress':
      return 'bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-300';
    case 'Aborted':
      return 'bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-300';
    default:
      return 'bg-gray-100 text-gray-800 dark:bg-gray-900 dark:text-gray-300';
  }
}

function getIndicatorColor(status: string): string {
  switch (status) {
    case 'Completed':
      return 'bg-green-500';
    case 'In Progress':
      return 'bg-blue-500';
    default:
      return 'bg-red-500';
  }
}

export async function RecentActivity() {
  const bioprocessData = await fetchBioprocessGridData();

  const recentBatches = bioprocessData
    .sort((a, b) => new Date(b.startTime).getTime() - new Date(a.startTime).getTime())
    .slice(0, 4);

  return (
    <div className="space-y-4">
      {recentBatches.map((batch) => (
        <div key={batch.id} className="flex items-center space-x-4">
          <div className={`h-2 w-2 rounded-full ${getIndicatorColor(batch.status)}`} />
          <div className="space-y-1 flex-1 min-w-0">
            <p className="text-sm font-medium leading-none">{batch.batchId}</p>
            <div className="flex items-center space-x-2">
              <Badge variant="secondary" className={getStatusColor(batch.status)}>
                {batch.status}
              </Badge>
              <p className="text-xs text-muted-foreground">{batch.scale}</p>
            </div>
          </div>
          <div className="text-right">
            <p className="text-sm text-muted-foreground">
              {new Date(batch.startTime).toLocaleDateString()}
            </p>
          </div>
        </div>
      ))}
    </div>
  );
}
