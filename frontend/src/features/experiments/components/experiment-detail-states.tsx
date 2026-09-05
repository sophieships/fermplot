'use client';

import Link from 'next/link';
import { Skeleton } from '@/components/ui/skeleton';

export function ExperimentDetailSkeleton() {
  return (
    <div className="space-y-6" data-testid="experiment-detail-skeleton" aria-busy="true">
      <Skeleton className="h-8 w-72" />
      <Skeleton className="h-4 w-56" />
      <Skeleton className="h-24" />
      <Skeleton className="h-64" />
    </div>
  );
}

// Says nothing about why: an experiment in another workspace answers 404 exactly as a
// deleted one does.
export function ExperimentNotFound() {
  return (
    <div className="flex flex-col items-center justify-center py-16 text-center">
      <h2 className="mb-2 text-xl font-semibold">Experiment not found</h2>
      <p className="text-muted-foreground mb-4">
        The experiment you&apos;re looking for doesn&apos;t exist or has been removed.
      </p>
      <Link
        href="/experiments"
        className="text-primary underline underline-offset-4 hover:text-primary/80"
      >
        Back to Experiments
      </Link>
    </div>
  );
}

export function ExperimentLoadError({
  message,
  onRetry,
}: {
  message: string;
  onRetry: () => void;
}) {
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
