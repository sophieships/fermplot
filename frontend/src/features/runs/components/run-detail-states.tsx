'use client';

import Link from 'next/link';
import { Skeleton } from '@/components/ui/skeleton';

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
      <h2 className="text-xl font-semibold mb-2">Run not found</h2>
      <p className="text-muted-foreground mb-4">
        The run you&apos;re looking for doesn&apos;t exist or has been removed.
      </p>
      <Link href="/runs" className="text-primary underline underline-offset-4 hover:text-primary/80">
        Back to Runs
      </Link>
    </div>
  );
}

export function RunLoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="flex flex-col items-center justify-center py-12 text-center">
      <p className="text-destructive mb-4">{message}</p>
      <button
        type="button"
        onClick={onRetry}
        className="text-primary underline underline-offset-4 hover:text-primary/80"
      >
        Retry
      </button>
    </div>
  );
}
