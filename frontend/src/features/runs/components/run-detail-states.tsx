'use client';

import { Skeleton } from '@/components/ui/skeleton';
import { Link } from '@/lib/navigation';

export function RunDetailSkeleton() {
  return (
    <div className="space-y-6">
      <Skeleton className="h-8 w-64" />
      <Skeleton className="h-4 w-48" />
      <div className="grid grid-cols-2 gap-4">
        <Skeleton className="h-24" />
        <Skeleton className="h-24" />
      </div>
      <Skeleton className="h-96" />
    </div>
  );
}

// Says nothing about why: a run in another workspace answers 404 exactly as a deleted one does.
export function RunNotFound() {
  return (
    <div className="flex flex-col items-center justify-center py-16 text-center">
      <h2 className="text-xl font-semibold mb-4">Run not found</h2>
      <Link
        href="/runs"
        className="text-primary underline underline-offset-4 hover:text-primary/80"
      >
        Back to runs
      </Link>
    </div>
  );
}
