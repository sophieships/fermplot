'use client';

import { IconAlertTriangle, IconHome, IconRefresh } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { isChunkLoadError } from '@/lib/error-utils';
import { usePathname, useRouter } from '@/lib/navigation';
import { cn } from '@/lib/utils';
import { ErrorBoundary } from './error-boundary';

type FallbackError = Error & { digest?: string };

interface FeatureErrorBoundaryProps {
  children: React.ReactNode;
  featureName?: string;
  minHeightClassName?: string;
}

export function FeatureErrorBoundary({
  children,
  featureName,
  minHeightClassName,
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

interface FeatureErrorFallbackProps {
  error: FallbackError;
  reset: () => void;
  featureName?: string;
  minHeightClassName?: string;
}

export function FeatureErrorFallback(props: FeatureErrorFallbackProps): React.ReactElement {
  const router = useRouter();
  const pathname = usePathname();
  // A soft navigation to the current route leaves the boundary in its error state.
  const onLeave = pathname !== '/' ? () => router.push('/') : undefined;
  return <ErrorFallbackCard {...props} onLeave={onLeave} />;
}

// global-error.tsx renders outside the app router, where useRouter throws.
export function ErrorFallbackCard({
  error,
  reset,
  featureName = 'This feature',
  minHeightClassName = 'min-h-[600px]',
  onLeave,
}: FeatureErrorFallbackProps & { onLeave?: () => void }): React.ReactElement {
  const staleChunk = isChunkLoadError(error);

  return (
    <div className={cn('flex items-center justify-center p-4', minHeightClassName)}>
      <Card className="w-full max-w-lg">
        <CardHeader>
          <div className="flex items-center gap-2">
            <IconAlertTriangle className="h-5 w-5 text-warning" />
            <CardTitle>{featureName} is temporarily unavailable</CardTitle>
          </div>
          {staleChunk ? (
            <CardDescription>
              The app was updated while this tab was open, so part of this page could not be
              downloaded. Reloading picks up the new version.
            </CardDescription>
          ) : null}
        </CardHeader>
        <CardContent>
          <div className="rounded-lg bg-muted p-4 mb-4 space-y-1">
            <p className="text-sm text-muted-foreground font-mono">{error.message}</p>
            {error.digest ? (
              <p className="text-xs text-muted-foreground">Error ID {error.digest}</p>
            ) : null}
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
            {onLeave && (
              <Button onClick={onLeave} variant="outline" className="flex-1">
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
