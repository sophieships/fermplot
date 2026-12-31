import { useQuery } from '@tanstack/react-query';
import { useContext } from 'react';
import { IngestionStatus } from '@/components/ingestion-status';
import { Button } from '@/components/ui/button';
import { RecentJobs } from '@/features/upload';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { importText } from '@/lib/import-message';
import { OPEN_JOB_STATUSES, pollingFailureMessage } from '@/lib/ingestion-polling';
import { useCurrentUser } from '@/providers/auth-provider';

export function DropJob({
  id,
  rejected,
  locked,
  onReview,
}: {
  id?: string | null;
  rejected?: boolean;
  locked: boolean;
  onReview?: () => void;
}) {
  const recent = useContext(RecentJobs).find((job) => job.id === id);
  const failed = rejected || recent?.status === 'failed' || recent?.status === 'dead_letter';
  const { scopeKey } = useCurrentUser();
  const job = useQuery({
    queryKey: ['drop-job', scopeKey, id],
    enabled: !!id && (!recent || failed),
    queryFn: ({ signal }) => ingestionsAPI.get(id ?? '', { signal }),
    refetchInterval: ({ state }) =>
      !recent && !rejected && state.data && OPEN_JOB_STATUSES.has(state.data.status) ? 5000 : false,
  });
  const status = recent?.status ?? (rejected ? 'failed' : job.data?.status);
  const review = status === 'failed' || status === 'dead_letter';
  if (!status) return <span>{job.error ? pollingFailureMessage(job.error) : 'Queued'}</span>;
  return (
    <>
      <IngestionStatus status={status} />
      {review && !onReview && <span>Save a corrected export in the watched folder.</span>}
      {review && onReview && (
        <Button size="sm" variant="outline" disabled={locked} onClick={onReview}>
          Review again
        </Button>
      )}
      {review && (
        <span className="text-destructive">
          {importText(job.data?.error_code ?? 'ingestion_failed', job.data?.safe_error_message)}
        </span>
      )}
    </>
  );
}
