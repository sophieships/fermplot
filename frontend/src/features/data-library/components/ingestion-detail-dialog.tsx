import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { lazy, Suspense } from 'react';
import { ExcelTimeNote } from '@/components/excel-time-note';
import { IngestionStatus } from '@/components/ingestion-status';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { isAPIError } from '@/lib/api/errors';
import { formatTimestamp } from '@/lib/format-timestamp';
import { importText } from '@/lib/import-message';
import { OPEN_JOB_STATUSES, pollingSuccessDelay } from '@/lib/ingestion-polling';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

const SourceActions = lazy(async () => ({
  default: (await import('@/components/source-actions')).SourceActions,
}));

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
    staleTime: 0,
    retry: retryUnlessRefused,
    meta: { handledErrorStatus: 404 },
    refetchInterval: ({ state }) =>
      state.status === 'success' && state.data && OPEN_JOB_STATUSES.has(state.data.status)
        ? pollingSuccessDelay(state.dataUpdateCount)
        : false,
  });
  const notVisible = isAPIError(error) && error.status === 404;

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle className="[overflow-wrap:anywhere]">
            {(notVisible ? null : job?.filename) || 'Ingestion details'}
          </DialogTitle>
          <DialogDescription className="sr-only">Ingestion status and run</DialogDescription>
        </DialogHeader>
        {notVisible ? (
          <Alert variant="error">
            <AlertDescription>This ingestion is not visible in this workspace.</AlertDescription>
          </Alert>
        ) : isError ? (
          <LoadError error={error} onRetry={() => void refetch()} />
        ) : job ? (
          <div className="space-y-3">
            <div className="text-muted-foreground flex flex-wrap items-center gap-2 text-sm">
              <IngestionStatus status={job.status} />
              <span>{formatTimestamp(job.completed_at ?? job.created_at, '—')}</span>
            </div>
            {(job.error_code || job.safe_error_message) && (
              <p className="text-sm">{importText(job.error_code, job.safe_error_message)}</p>
            )}
            {job.status === 'completed' && <ExcelTimeNote rows={job.result?.excel_time_rows} />}
            {job.filename && job.status === 'completed' && (
              <Suspense fallback={<Skeleton className="h-8" />}>
                <SourceActions
                  id={job.data_source_id}
                  runId={job.run_id}
                  filename={job.filename}
                  removed={job.removed}
                />
              </Suspense>
            )}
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
