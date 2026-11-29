'use client';

import { useEffect } from 'react';
import { ErrorFallbackCard } from '@/components/feature-error-boundary';

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error('Global error:', error);
  }, [error]);

  return (
    <html lang="en">
      <body>
        <ErrorFallbackCard
          error={error}
          reset={reset}
          featureName="Application"
          minHeightClassName="min-h-screen"
          // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- The global fallback renders outside the app router.
          onLeave={() => window.location.assign('/')}
        />
      </body>
    </html>
  );
}
