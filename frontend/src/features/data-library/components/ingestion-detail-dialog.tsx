import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import { IngestionStatus } from '@/features/upload';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { formatTimestamp } from '@/lib/format-timestamp';
import { useCurrentUser } from '@/providers/auth-provider';

export function IngestionDetailDialog({ jobId, onClose }: { jobId: string; onClose: () => void }) {
  const { scopeKey } = useCurrentUser();
  const {
    data: job,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ['data-library', scopeKey, 'ingestion', jobId],
    queryFn: ({ signal }) => ingestionsAPI.get(jobId, { signal }),
  });

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle className="[overflow-wrap:anywhere]">
            {job?.filename || 'Ingestion details'}
          </DialogTitle>
          <DialogDescription className="sr-only">Ingestion status and run</DialogDescription>
        </DialogHeader>
        {isError ? (
          <LoadError error={error} onRetry={() => void refetch()} />
        ) : job ? (
          <div className="space-y-3">
            <div className="text-muted-foreground flex flex-wrap items-center gap-2 text-sm">
              <IngestionStatus status={job.status} />
              <span>{formatTimestamp(job.completed_at ?? job.created_at, '—')}</span>
            </div>
            {job.safe_error_message && <p className="text-sm">{job.safe_error_message}</p>}
            {job.run_id && (
              <Button asChild variant="outline" size="sm">
                <Link to="/runs/$id" params={{ id: job.run_id }}>
                  Open run
                </Link>
              </Button>
            )}
          </div>
        ) : (
          <Skeleton className="h-16 w-full" />
        )}
      </DialogContent>
    </Dialog>
  );
}
