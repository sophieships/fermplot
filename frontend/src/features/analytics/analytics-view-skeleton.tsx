export function GridSkeleton() {
  return (
    <div className="mb-8">
      <div className="h-6 bg-gray-200 dark:bg-gray-700 rounded w-1/4 mb-2" />
      <div className="h-64 bg-gray-200 dark:bg-gray-700 rounded-lg animate-pulse" />
    </div>
  );
}

export function ChartSkeleton() {
  return (
    <div>
      <div className="h-6 bg-gray-200 dark:bg-gray-700 rounded w-1/4 mb-2" />
      <div className="h-96 bg-gray-200 dark:bg-gray-700 rounded-lg animate-pulse" />
    </div>
  );
}

export function AnalyticsViewSkeleton() {
  return (
    <div className="container mx-auto py-4">
      <div className="h-8 bg-gray-200 dark:bg-gray-700 rounded w-1/3 mb-4 animate-pulse" />
      <GridSkeleton />
      <ChartSkeleton />
    </div>
  );
}
