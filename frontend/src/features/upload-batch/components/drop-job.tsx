import { useQuery } from '@tanstack/react-query';
import { IngestionStatus } from '@/components/ingestion-status';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { importText } from '@/lib/import-message';
import { OPEN_JOB_STATUSES, pollingFailureMessage } from '@/lib/ingestion-polling';
import { useCurrentUser } from '@/providers/auth-provider';

export function DropJob({ id }: { id: string }) {
  const { scopeKey } = useCurrentUser();
  const job = useQuery({
    queryKey: ['drop-job', scopeKey, id],
    queryFn: ({ signal }) => ingestionsAPI.get(id, { signal }),
    refetchInterval: ({ state }) =>
      state.data && OPEN_JOB_STATUSES.has(state.data.status) ? 5000 : false,
  });
  if (job.error) return <span>{pollingFailureMessage(job.error)}</span>;
  if (!job.data) return <span>Queued</span>;
  return (
    <>
      <IngestionStatus status={job.data.status} />
      {(job.data.error_code || job.data.safe_error_message) && (
        <span className="text-destructive">
          {importText(job.data.error_code, job.data.safe_error_message)}
        </span>
      )}
    </>
  );
}
