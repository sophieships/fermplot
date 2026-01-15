import { Suspense } from 'react';
import { FeatureErrorBoundary } from './feature-error-boundary';

interface AsyncBoundaryProps {
  children: React.ReactNode;
  fallback: React.ReactNode;
  errorFallbackName?: string;
}

export function AsyncBoundary({
  children,
  fallback,
  errorFallbackName = 'This component',
}: AsyncBoundaryProps): React.ReactElement {
  return (
    <FeatureErrorBoundary featureName={errorFallbackName}>
      <Suspense fallback={fallback}>{children}</Suspense>
    </FeatureErrorBoundary>
  );
}
