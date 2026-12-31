import { skipToken, useMutation, useQuery } from '@tanstack/react-query';
import { useRef } from 'react';
import { Button } from '@/components/ui/button';
import { type PendingReview, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { useCurrentUser } from '@/providers/auth-provider';
import { reviewKey } from '../hooks/source-review';

export function SourceReviewProgress({ id, reading }: { id: string; reading?: boolean }) {
  const message = useRef<HTMLSpanElement>(null);
  const { scopeKey } = useCurrentUser();
  const { data } = useQuery<PendingReview | null>({
    queryKey: reviewKey(scopeKey, id),
    queryFn: skipToken,
  });
  const cancel = useMutation({ mutationFn: (job: string) => sourceFilesAPI.cancelReview(id, job) });
  if (!data) return reading ? <p>Reading…</p> : null;
  const current = cancel.variables === data.job_id;
  const cancelling = current && (cancel.isPending || cancel.isSuccess);
  const stop = () => {
    message.current?.focus();
    cancel.mutate(data.job_id);
  };
  return (
    <div className="my-3 flex flex-wrap items-center gap-3">
      <span ref={message} role="status" tabIndex={-1} className="text-sm">
        {cancelling
          ? 'Cancelling review…'
          : data.state === 'queued'
            ? 'Waiting to read file…'
            : 'Reading file…'}
      </span>
      <Button type="button" variant="outline" size="sm" disabled={cancelling} onClick={stop}>
        Cancel review
      </Button>
      {current && cancel.isError && <span role="alert">Could not cancel. Try again.</span>}
    </div>
  );
}

export function ReviewHeading({ title, dismiss }: { title: string; dismiss: () => void }) {
  return (
    <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
      <h3 className="break-all font-medium">{title}</h3>
      <Button type="button" variant="outline" onClick={dismiss}>
        Dismiss review
      </Button>
    </div>
  );
}
