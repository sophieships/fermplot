'use client';

import { Link } from '@tanstack/react-router';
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
      <h2 className="mb-4 text-xl font-semibold">Experiment not found</h2>
      <Link
        to="/experiments"
        className="text-primary underline underline-offset-4 hover:text-primary/80"
      >
        Back to experiments
      </Link>
    </div>
  );
}
