'use client';

import { AlertTriangle, Home, RefreshCw } from 'lucide-react';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { isChunkLoadError } from '@/lib/error-utils';
import { ErrorBoundary } from './error-boundary';

interface FeatureErrorBoundaryProps {
  children: React.ReactNode;
  featureName?: string;
}

export function FeatureErrorBoundary({
  children,
  featureName = 'This feature',
}: FeatureErrorBoundaryProps): React.ReactElement {
  return (
    <ErrorBoundary
      fallback={({ error, reset }) => (
        <FeatureErrorFallback error={error} reset={reset} featureName={featureName} />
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
}: {
  error: Error;
  reset: () => void;
  featureName: string;
}) {
  const router = useRouter();
  const staleChunk = isChunkLoadError(error);

  return (
    <div className="flex items-center justify-center min-h-[600px] p-4">
      <Card className="w-full max-w-lg">
        <CardHeader>
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-5 w-5 text-warning" />
            <CardTitle>{featureName} is temporarily unavailable</CardTitle>
          </div>
          <CardDescription>
            {staleChunk
              ? 'Part of this page could not be downloaded, usually because the app was updated while this tab was open. Reloading picks up the new version.'
              : 'We encountered an issue loading this section. You can try refreshing or return to the dashboard.'}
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
              <RefreshCw className="mr-2 h-4 w-4" />
              {staleChunk ? 'Reload' : 'Retry'}
            </Button>
            <Button onClick={() => router.push('/')} variant="outline" className="flex-1">
              <Home className="mr-2 h-4 w-4" />
              Dashboard
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
