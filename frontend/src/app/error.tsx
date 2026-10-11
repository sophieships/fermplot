'use client';

import { useEffect } from 'react';
import { FeatureErrorFallback } from '@/components/feature-error-boundary';

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <FeatureErrorFallback
      error={error}
      reset={reset}
      featureName="Application"
      minHeightClassName="min-h-screen"
    />
  );
}
