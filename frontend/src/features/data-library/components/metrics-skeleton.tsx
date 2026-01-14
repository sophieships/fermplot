import { Skeleton } from '@/components/ui/skeleton';

export function MetricsSkeleton() {
  return (
    <div className="flex h-full flex-col gap-4">
      <div className="space-y-2">
        <Skeleton className="h-10 w-full" />
      </div>

      <div className="flex-1 space-y-4 overflow-hidden">
        {[1, 2, 3].map((groupIndex) => (
          <div key={groupIndex} className="space-y-2">
            <Skeleton className="h-6 w-40" />
            <div className="space-y-1">
              {[1, 2, 3, 4].map((itemIndex) => (
                <Skeleton key={itemIndex} className="h-10 w-full" />
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
