'use client';

import { useEffect } from 'react';
import { FeatureErrorFallback } from '@/components/feature-error-boundary';

export default function AnalyticsError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error('Analytics error:', error);
  }, [error]);

  return <FeatureErrorFallback error={error} reset={reset} featureName="Analytics" />;
}
