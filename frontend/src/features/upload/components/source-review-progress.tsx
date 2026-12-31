import { skipToken, useMutation, useQuery } from '@tanstack/react-query';
import { useRef } from 'react';
import { Button } from '@/components/ui/button';
import { type PendingReview, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { useCurrentUser } from '@/providers/auth-provider';
import { reviewKey } from '../hooks/source-review';

export function SourceReviewProgress({ id }: { id: string }) {
  const message = useRef<HTMLSpanElement>(null);
  const { scopeKey } = useCurrentUser();
  const { data } = useQuery<PendingReview | null>({
    queryKey: reviewKey(scopeKey, id),
    queryFn: skipToken,
  });
  const cancel = useMutation({ mutationFn: (job: string) => sourceFilesAPI.cancelReview(id, job) });
  const cancelling = cancel.variables === data?.job_id && (cancel.isPending || cancel.isSuccess);
  return (
    <div className={data ? 'my-3 flex flex-wrap items-center gap-3' : undefined}>
      <span ref={message} role="status" tabIndex={-1} className="text-sm">
        {data &&
          (cancelling
            ? 'Cancelling review…'
            : data.state === 'queued'
              ? 'Waiting to read file…'
              : 'Reading file…')}
      </span>
      {data && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={cancelling}
          onClick={() => {
            message.current?.focus();
            cancel.mutate(data.job_id);
          }}
        >
          Cancel review
        </Button>
      )}
      {data && cancel.isError && cancel.variables === data.job_id && (
        <span role="alert">Could not cancel. Try again.</span>
      )}
    </div>
  );
}
