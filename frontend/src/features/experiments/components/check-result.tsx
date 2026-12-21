import { useQuery } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { z } from 'zod';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { type ArtifactMaterializationRead, checkResult } from '@/lib/api/endpoints/artifacts';
import { isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';
import { dynamic } from '@/lib/dynamic';
import { useCurrentUser } from '@/providers/auth-provider';

const Comparison = dynamic(() => import('./result-comparison'), {
  loading: () => <div role="status">Loading comparison…</div>,
});

const WholeStudyOffer = z.object({
  code: z.literal('review_conditions_unsupported'),
  can_preview_whole: z.literal(true),
});

type Source =
  | { experimentId: string; saved?: never }
  | { saved: ArtifactMaterializationRead; experimentId?: never };

export function CheckResult(source: Source) {
  const { scopeKey, principal } = useCurrentUser();
  const workspaceId = principal?.active_workspace?.id;
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm" variant="outline">
          {source.saved ? 'Check this result' : 'Open analysis draft'}
        </Button>
      </DialogTrigger>
      {open && workspaceId && (
        <ReviewDialog key={scopeKey} source={source} workspaceId={workspaceId} />
      )}
    </Dialog>
  );
}

function ReviewDialog({ source, workspaceId }: { source: Source; workspaceId: string }) {
  const instance = useId();
  const [file, setFile] = useState<{ draft: File; revision: number }>();
  const [whole, setWhole] = useState(false);
  const target = source.saved ? { saved: source.saved.id } : { experiment: source.experimentId };
  const review = useQuery({
    queryKey: ['result-review', workspaceId, instance, target, file?.revision, whole],
    enabled: Boolean(source.saved || file),
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    queryFn: async ({ signal }) => {
      const draft = file?.draft;
      if (source.saved)
        return checkResult(
          { materialization_id: source.saved.id, whole_current: whole },
          { workspaceId, signal }
        );
      if (!draft || draft.size > 256 * 1024)
        throw new Error('Choose a JSON draft of at most 256 KiB.');
      const text = new TextDecoder('utf-8', { fatal: true }).decode(await draft.arrayBuffer());
      return checkResult(
        { experiment_id: source.experimentId, draft_json: text, whole_current: whole },
        { workspaceId, signal }
      );
    },
  });
  return (
    <DialogContent
      variant="flush"
      className="max-h-[90dvh] min-w-0 grid-rows-[auto_minmax(0,1fr)] overflow-hidden sm:max-w-5xl"
    >
      <DialogHeader variant="bordered">
        <DialogTitle>Check this result</DialogTitle>
        <DialogDescription className="sr-only">
          Compare treatment results and inspect the runs behind them.
        </DialogDescription>
      </DialogHeader>
      <div className="min-w-0 space-y-5 overflow-y-auto p-4 sm:p-6">
        {!source.saved && (
          <label className="grid gap-2 text-sm font-medium">
            Analysis draft · JSON up to 256 KiB
            <Input
              type="file"
              accept=".json,application/json"
              disabled={review.isFetching}
              onChange={(event) => {
                const next = event.target.files?.[0];
                if (!next) return;
                setWhole(false);
                setFile({ draft: next, revision: (file?.revision ?? 0) + 1 });
              }}
            />
          </label>
        )}
        {review.isFetching && <div role="status">Checking the current study…</div>}
        {review.error && <LoadError error={review.error} onRetry={() => void review.refetch()} />}
        {!whole &&
          isAPIError(review.error) &&
          problemDetail(review.error.body, WholeStudyOffer) && (
            <Button size="sm" variant="outline" onClick={() => setWhole(true)}>
              Preview whole current study
            </Button>
          )}
        {!review.error && review.data && (
          <Comparison
            review={review.data}
            saved={source.saved}
            switchScope={() => setWhole(!whole)}
          />
        )}
      </div>
    </DialogContent>
  );
}
