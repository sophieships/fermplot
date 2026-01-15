// Skeleton for the grid section
export function GridSkeleton() {
  return (
    <div className="mb-8">
      <div className="h-6 bg-gray-200 dark:bg-gray-700 rounded w-1/4 mb-2"></div>{' '}
      {/* Skeleton for h2 */}
      <div className="h-64 bg-gray-200 dark:bg-gray-700 rounded-lg animate-pulse"></div>{' '}
      {/* Skeleton for Grid */}
    </div>
  );
}

// Skeleton for the chart section
export function ChartSkeleton() {
  return (
    <div>
      <div className="h-6 bg-gray-200 dark:bg-gray-700 rounded w-1/4 mb-2"></div>{' '}
      {/* Skeleton for h2 */}
      <div className="h-96 bg-gray-200 dark:bg-gray-700 rounded-lg animate-pulse"></div>{' '}
      {/* Skeleton for Chart */}
    </div>
  );
}

// Main skeleton that includes the header and can be used for the overall page
export function AnalyticsViewSkeleton() {
  return (
    <div className="container mx-auto py-4">
      <div className="h-8 bg-gray-200 dark:bg-gray-700 rounded w-1/3 mb-4 animate-pulse"></div>{' '}
      {/* Skeleton for h1 */}
      <GridSkeleton />
      <ChartSkeleton />
    </div>
  );
}
