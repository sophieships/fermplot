'use client';

import { IconAlertTriangle, IconHome, IconRefresh } from '@tabler/icons-react';
import { usePathname, useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { isChunkLoadError } from '@/lib/error-utils';
import { cn } from '@/lib/utils';
import { ErrorBoundary } from './error-boundary';

interface FeatureErrorBoundaryProps {
  children: React.ReactNode;
  featureName?: string;
  /** Height the fallback reserves. Shrink it when the boundary guards a widget
   * rather than a whole route, or the failure stretches its grid track. */
  minHeightClassName?: string;
}

export function FeatureErrorBoundary({
  children,
  featureName = 'This feature',
  minHeightClassName = 'min-h-[600px]',
}: FeatureErrorBoundaryProps): React.ReactElement {
  return (
    <ErrorBoundary
      fallback={({ error, reset }) => (
        <FeatureErrorFallback
          error={error}
          reset={reset}
          featureName={featureName}
          minHeightClassName={minHeightClassName}
        />
      )}
    >
      {children}
    </ErrorBoundary>
  );
}

function FeatureErrorFallback({
  error,
  reset,
  featureName,
  minHeightClassName,
}: {
  error: Error;
  reset: () => void;
  featureName: string;
  minHeightClassName: string;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const staleChunk = isChunkLoadError(error);
  // Offering "Dashboard" from the dashboard is a soft navigation to the route
  // you are already on: the boundary keeps its error state and nothing happens.
  const canLeave = pathname !== '/';

  return (
    <div className={cn('flex items-center justify-center p-4', minHeightClassName)}>
      <Card className="w-full max-w-lg">
        <CardHeader>
          <div className="flex items-center gap-2">
            <IconAlertTriangle className="h-5 w-5 text-warning" />
            <CardTitle>{featureName} is temporarily unavailable</CardTitle>
          </div>
          <CardDescription>
            {staleChunk
              ? 'Part of this page could not be downloaded, usually because the app was updated while this tab was open. Reloading picks up the new version.'
              : canLeave
                ? 'We encountered an issue loading this section. You can try refreshing or return to the dashboard.'
                : 'We encountered an issue loading this section. You can try refreshing it.'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="rounded-lg bg-muted p-4 mb-4">
            <p className="text-sm text-muted-foreground font-mono">{error.message}</p>
          </div>
          <div className="flex gap-2">
            <Button
              onClick={staleChunk ? () => window.location.reload() : reset}
              variant="default"
              className="flex-1"
            >
              <IconRefresh className="mr-2 h-4 w-4" />
              {staleChunk ? 'Reload' : 'Retry'}
            </Button>
            {canLeave && (
              <Button onClick={() => router.push('/')} variant="outline" className="flex-1">
                <IconHome className="mr-2 h-4 w-4" />
                Dashboard
              </Button>
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
