import { skipToken, useMutation, useQuery } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { type PendingReview, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { useCurrentUser } from '@/providers/auth-provider';
import { reviewKey } from '../hooks/source-review';

export function SourceReviewProgress({ id }: { id: string }) {
  const { scopeKey } = useCurrentUser();
  const { data } = useQuery<PendingReview | null>({
    queryKey: reviewKey(scopeKey, id),
    queryFn: skipToken,
  });
  const cancel = useMutation({ mutationFn: (job: string) => sourceFilesAPI.cancelReview(id, job) });
  if (!data) return null;
  return (
    <div className="my-3 flex flex-wrap items-center gap-3">
      <span role="status" className="text-sm">
        {data.state === 'queued' ? 'Waiting to read file…' : 'Reading file…'}
      </span>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={cancel.isPending}
        onClick={() => cancel.mutate(data.job_id)}
      >
        Cancel review
      </Button>
      {cancel.isError && cancel.variables === data.job_id && (
        <span role="alert">Could not cancel. Try again.</span>
      )}
    </div>
  );
}
