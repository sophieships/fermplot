import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { pollingFailureMessage } from '@/lib/ingestion-polling';

export function StatusUnavailable({
  error,
  retry,
  fetching = false,
}: {
  error: unknown;
  retry: () => void;
  fetching?: boolean;
}): React.ReactElement {
  return (
    <Alert variant="warning" role="status">
      <AlertTitle>Status unavailable</AlertTitle>
      <AlertDescription className="block space-y-2">
        <p>{pollingFailureMessage(error)} Any displayed progress is the last known status.</p>
        <Button variant="outline" size="sm" onClick={retry} disabled={fetching}>
          {fetching ? 'Checking status…' : 'Retry status'}
        </Button>
      </AlertDescription>
    </Alert>
  );
}
