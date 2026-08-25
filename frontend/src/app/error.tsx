'use client';

import { IconAlertCircle, IconRefresh } from '@tabler/icons-react';
import { useEffect } from 'react';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';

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
    <div className="flex items-center justify-center min-h-screen p-4">
      <Card className="w-full max-w-lg">
        <CardHeader>
          <div className="flex items-center gap-2">
            <IconAlertCircle className="h-6 w-6 text-destructive" />
            <CardTitle>Application Error</CardTitle>
          </div>
          <CardDescription>
            An unexpected error has occurred. Our team has been notified and is working to resolve
            the issue.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="rounded-lg bg-muted p-4">
            <p className="text-sm font-medium mb-2">Error Message:</p>
            <p className="text-sm text-muted-foreground font-mono">
              {error.message || 'An unknown error occurred'}
            </p>
          </div>
          {error.digest && (
            <div className="text-xs text-muted-foreground">Error ID: {error.digest}</div>
          )}
        </CardContent>
        <CardFooter className="flex gap-2">
          <Button onClick={reset} className="flex-1">
            <IconRefresh className="mr-2 h-4 w-4" />
            Try Again
          </Button>
          <Button variant="outline" onClick={() => window.location.assign('/')} className="flex-1">
            Go Home
          </Button>
        </CardFooter>
      </Card>
    </div>
  );
}
