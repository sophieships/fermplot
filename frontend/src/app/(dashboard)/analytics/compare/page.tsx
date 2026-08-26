import { Suspense } from 'react';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import CompareView from '@/features/comparison/compare-view';
import { CompareSkeleton } from '@/features/comparison/components/compare-states';

export default function ComparePage() {
  return (
    <FeatureErrorBoundary featureName="Compare">
      {/* The skeleton is the real grid, so the page does not reflow when the cohort lands. */}
      <Suspense
        fallback={
          <div className="px-4 py-5 lg:px-6 2xl:px-8">
            <CompareSkeleton />
          </div>
        }
      >
        <CompareView />
      </Suspense>
    </FeatureErrorBoundary>
  );
}
