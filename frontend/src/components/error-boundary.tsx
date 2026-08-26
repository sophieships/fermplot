'use client';

import { IconAlertCircle } from '@tabler/icons-react';
import React from 'react';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';

interface ErrorBoundaryProps {
  children: React.ReactNode;
  fallback?: React.ComponentType<{ error: Error; reset: () => void }>;
  /**
   * Told what this boundary is holding: the error when it catches one, null when it is
   * reset.
   *
   * For a caller that has to report the failure somewhere other than the fallback — a
   * grid of panels counting how many of them are down. Reported from here rather than
   * from an effect inside the fallback, because a `fallback` prop written inline is a new
   * component type on every parent render, and a fallback with an effect would therefore
   * unmount and remount every time the parent re-rendered in response to it.
   */
  onError?: (error: Error | null) => void;
}

interface ErrorBoundaryState {
  hasError: boolean;
  error: Error | null;
}

export class ErrorBoundary extends React.Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: React.ErrorInfo) {
    console.error('Error caught by boundary:', error, errorInfo);
    // TODO: Integrate with error tracking service (e.g., Sentry)
    this.props.onError?.(error);
  }

  componentWillUnmount() {
    // A boundary that goes away is no longer holding anything, and a caller counting
    // failures must not keep counting one it can no longer see.
    if (this.state.hasError) this.props.onError?.(null);
  }

  reset = () => {
    this.setState({ hasError: false, error: null });
    this.props.onError?.(null);
  };

  render() {
    if (this.state.hasError && this.state.error) {
      const FallbackComponent = this.props.fallback || DefaultErrorFallback;
      return <FallbackComponent error={this.state.error} reset={this.reset} />;
    }

    return this.props.children;
  }
}

function DefaultErrorFallback({ error, reset }: { error: Error; reset: () => void }) {
  return (
    <div className="flex items-center justify-center min-h-[400px] p-4">
      <Card className="w-full max-w-md">
        <CardHeader>
          <div className="flex items-center gap-2">
            <IconAlertCircle className="h-5 w-5 text-destructive" />
            <CardTitle>Something went wrong</CardTitle>
          </div>
          <CardDescription>
            An unexpected error occurred. Please try again or contact support if the problem
            persists.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <details className="text-sm text-muted-foreground">
            <summary className="cursor-pointer">Error details</summary>
            <pre className="mt-2 overflow-auto p-2 bg-muted rounded text-xs">{error.message}</pre>
          </details>
        </CardContent>
        <CardFooter>
          <Button onClick={reset} className="w-full">
            Try again
          </Button>
        </CardFooter>
      </Card>
    </div>
  );
}
