'use client';

import { IconAlertCircle, IconArrowLeft, IconRefresh } from '@tabler/icons-react';
import { useRouter } from 'next/navigation';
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

export default function AnalyticsError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  const router = useRouter();

  useEffect(() => {
    console.error('Analytics error:', error);
  }, [error]);

  return (
    <div className="container mx-auto flex items-center justify-center min-h-[600px] p-4">
      <Card className="w-full max-w-lg">
        <CardHeader>
          <div className="flex items-center gap-2">
            <IconAlertCircle className="h-5 w-5 text-destructive" />
            <CardTitle>Analytics Loading Error</CardTitle>
          </div>
          <CardDescription>
            We couldn&apos;t load the analytics data. This might be due to a connection issue or
            temporary server problem.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="rounded-lg bg-muted p-4">
            <p className="text-sm font-medium mb-1">Technical Details:</p>
            <p className="text-sm text-muted-foreground font-mono">{error.message}</p>
          </div>
          <div className="text-sm text-muted-foreground">
            Try refreshing the page or check back in a few moments.
          </div>
        </CardContent>
        <CardFooter className="flex gap-2">
          <Button onClick={() => router.back()} variant="outline" className="flex-1">
            <IconArrowLeft className="mr-2 h-4 w-4" />
            Go Back
          </Button>
          <Button onClick={reset} className="flex-1">
            <IconRefresh className="mr-2 h-4 w-4" />
            Retry
          </Button>
        </CardFooter>
      </Card>
    </div>
  );
}
