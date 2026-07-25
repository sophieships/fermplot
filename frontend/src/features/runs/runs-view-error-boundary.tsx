'use client';

import { IconAlertCircle } from '@tabler/icons-react';
import { Component, type ErrorInfo, type ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import { isChunkLoadError } from '@/lib/error-utils';

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  error: Error | null;
}

export class RunsViewErrorBoundary extends Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('RunsView error boundary caught:', error, info);
  }

  render() {
    if (this.state.hasError) {
      // React.lazy memoizes a failed chunk load, so resetting the boundary
      // cannot recover from one -- only a reload can.
      const staleChunk = isChunkLoadError(this.state.error);

      return (
        <div className="flex flex-col items-center justify-center py-16 px-4 text-center min-h-[50vh]">
          <IconAlertCircle className="h-12 w-12 text-destructive mb-4" />
          <h3 className="text-lg font-semibold mb-2">Something went wrong</h3>
          <p className="text-gray-500 dark:text-gray-400 mb-4 max-w-md">
            {staleChunk
              ? 'Part of this page could not be downloaded, usually because the app was updated while this tab was open. Reloading picks up the new version.'
              : this.state.error?.message}
          </p>
          <Button
            variant="outline"
            onClick={
              staleChunk
                ? () => window.location.reload()
                : () => this.setState({ hasError: false, error: null })
            }
          >
            {staleChunk ? 'Reload' : 'Try Again'}
          </Button>
        </div>
      );
    }

    return this.props.children;
  }
}
