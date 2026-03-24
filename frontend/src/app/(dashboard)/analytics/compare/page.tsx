import { Suspense } from 'react';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import ComparisonView from '@/features/comparison/comparison-view';

export default function ComparePage() {
  return (
    <FeatureErrorBoundary featureName="Compare">
      <Suspense fallback={<div className="px-4 lg:px-6 2xl:px-8 py-4">Loading...</div>}>
        <ComparisonView />
      </Suspense>
    </FeatureErrorBoundary>
  );
}
