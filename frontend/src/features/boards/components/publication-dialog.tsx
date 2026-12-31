import { Link } from '@tanstack/react-router';
import { useMemo, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { StatusMetaBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import { BoardItemEvidence } from '@/features/boards/components/board-item-evidence';
import { authorshipLabel, authorshipNote } from '@/features/boards/lib/board-display';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { isValidationError } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';
import type { StatusMeta } from '@/lib/status';
import { toast } from '@/lib/toast';
import { PUBLICATION_RENDER_OPTIONS } from '@/lib/validation/reports.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { usePublicationReview } from '../hooks/use-publication-review';
import { useReportCommand } from '../hooks/use-report-command';
import {
  coherenceByItem,
  itemProblems,
  type PublicationProblem,
  publicationRequest,
  sizeProblem,
  sourceSummary,
} from '../lib/publication-review';

type PublicationReviewData = NonNullable<ReturnType<typeof usePublicationReview>['data']>;

const READY: StatusMeta = {
  label: 'Ready to publish',
  textClass: 'text-success',
  bgClass: 'bg-success-bg',
  border: 'solid',
};
const CHECK: StatusMeta = {
  label: 'Check before publishing',
  textClass: 'text-warning',
  bgClass: 'bg-warning-bg',
  border: 'solid',
};
const BLOCKED: StatusMeta = {
  label: 'Blocks publishing',
  textClass: 'text-error',
  bgClass: 'bg-error-bg',
  border: 'solid',
};

function statusOf(problems: readonly PublicationProblem[]): StatusMeta {
  if (problems.some((problem) => problem.blocks)) return BLOCKED;
  return problems.length ? CHECK : READY;
}

function ReviewItems({
  review,
  changedItems,
  problemsByItem,
  onReload,
}: {
  review: PublicationReviewData;
  changedItems: readonly string[];
  problemsByItem: readonly PublicationProblem[][];
  onReload: () => void;
}) {
  return (
    <ol className="space-y-4">
      {review.data.items.map((item, index) => {
        const materialization = review.materials[index];
        const changed = changedItems.includes(item.item_key);
        const author = review.narrativeVersions[index]?.author;
        const problems = problemsByItem[index];
        const sources = sourceSummary(materialization);
        return (
          <li
            key={item.item_key}
            aria-label={item.title}
            className="space-y-2 border-t pt-4 [overflow-wrap:anywhere] first:border-t-0 first:pt-0"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-medium">
                {index + 1}. {item.title}
              </h3>
              <StatusMetaBadge meta={statusOf(problems)} />
            </div>
            {author ? (
              <div className="text-sm">
                <p>
                  {author.actor_name} ·{' '}
                  {authorshipLabel(author.principal_type === 'user' ? 'human' : 'agent', author)}
                </p>
                {authorshipNote(author) ? <p>{authorshipNote(author)}</p> : null}
              </div>
            ) : null}
            {item.caption ? <p className="text-muted-foreground text-sm">{item.caption}</p> : null}
            {sources ? <p className="text-muted-foreground text-sm">{sources}</p> : null}
            {problems.length ? (
              <ul
                className="list-disc space-y-1 pl-5 text-sm"
                aria-label={`Problems with ${item.title}`}
              >
                {problems.map((problem, problemIndex) => (
                  <li
                    key={problemIndex}
                    className={problem.blocks ? 'text-error font-medium' : 'text-warning'}
                  >
                    {problem.text}
                  </li>
                ))}
              </ul>
            ) : null}
            <details key={item.materialization_id} open={changed || item.binding === 'current'}>
              <summary className="cursor-pointer text-sm font-medium">
                {changed ? 'Preview updated evidence' : 'Preview'}
              </summary>
              <div className="mt-2">
                <BoardItemEvidence
                  result={{
                    data: materialization,
                    isPending: false,
                    error: null,
                    refetch: onReload,
                  }}
                  title={item.title}
                  render={PUBLICATION_RENDER_OPTIONS}
                />
              </div>
            </details>
          </li>
        );
      })}
    </ol>
  );
}

function PublicationReview({
  boardId,
  title,
  disabled,
  command,
}: {
  boardId: string;
  title: string;
  disabled: boolean;
  command: ReturnType<typeof useReportCommand>;
}) {
  const query = usePublicationReview(boardId);
  const [consent, setConsent] = useState<'publish' | 'retry'>();
  const confirmed = consent === 'publish' || (consent === 'retry' && !!command.retry);
  const capabilities = useSessionCapabilities();
  const review = query.data;
  const [shown, setShown] = useState<{
    etag: string;
    pins: Map<string, string>;
    changed: string[];
  }>();
  if (review) {
    const { items } = review.data;
    const changed = items
      .filter((item) => shown && shown.pins.get(item.item_key) !== item.materialization_id)
      .map((item) => item.item_key);
    if (shown?.etag !== review.etag || shown.pins.size !== items.length || changed.length) {
      setShown({
        etag: review.etag,
        pins: new Map(items.map((item) => [item.item_key, item.materialization_id])),
        changed: [...new Set([...(shown?.changed ?? []), ...changed])],
      });
      setConsent(undefined);
    }
  }
  const loading = query.isPending || query.isFetching;
  const allowed =
    !capabilities.isLoading && !capabilities.error && capabilities.can('reports.publish');
  const reload = () => {
    setConsent(undefined);
    query
      .refetch()
      .then((reloaded) => {
        if (!reloaded.error && command.conflict) command.reset();
      })
      .catch((failure: unknown) => toast.error(getApiErrorMessage(failure)));
  };

  const problemsByItem = useMemo(() => {
    if (!review) return [];
    const coherence = coherenceByItem(review.materials);
    const titles = new Map(review.data.items.map((item) => [item.item_key, item.title]));
    return review.data.items.map((item, index) =>
      itemProblems(item, review.materials[index], coherence[index], titles)
    );
  }, [review]);

  const header = (
    <DialogHeader variant="bordered" className="shrink-0">
      <DialogTitle>Publish {review?.data.board.title ?? title}</DialogTitle>
      <DialogDescription>
        Publishing saves a fixed copy to Reports. The copy cannot be edited; this board stays
        editable.
      </DialogDescription>
    </DialogHeader>
  );
  const result = command.receipt?.result;
  if (result)
    return (
      <>
        {header}
        <div role="status" className="space-y-3 px-6 py-5">
          <p>
            {result.kind === 'report_publication'
              ? 'Published to Reports.'
              : 'Publish request received.'}
          </p>
          {result.kind === 'report_publication' ? (
            <Link
              className="text-primary underline"
              to="/reports/$publication_id"
              params={{ publication_id: result.id }}
            >
              Open the published report
            </Link>
          ) : (
            <p>The report link is unavailable.</p>
          )}
        </div>
        <DialogFooter variant="bordered" className="shrink-0">
          <DialogClose asChild>
            <Button variant="outline">Close</Button>
          </DialogClose>
        </DialogFooter>
      </>
    );

  const blockers = new Set(
    problemsByItem.flatMap((problems, index) =>
      problems
        .filter((problem) => problem.blocks)
        .map((problem) => (problem.shared ? problem.text : `${index} ${problem.text}`))
    )
  ).size;
  const boardProblem = !review
    ? null
    : review.data.board.state !== 'active'
      ? review.data.board.state === 'archived'
        ? 'This board is archived and cannot be published.'
        : 'The board status is unknown.'
      : review.data.items.length === 0
        ? 'This board has no items to publish.'
        : sizeProblem(review.materials);
  const failure = query.error;
  const reason =
    loading || failure
      ? null
      : !allowed
        ? 'You do not have permission to publish in this workspace.'
        : boardProblem
          ? boardProblem
          : blockers
            ? blockers === 1
              ? '1 problem blocks publishing.'
              : `${blockers} problems block publishing.`
            : command.conflict
              ? 'The board changed. Reload it to continue.'
              : disabled && !command.retry
                ? 'Close this dialog and review the board before publishing.'
                : null;
  const ready = !loading && allowed && (!!command.retry || (!!review && !failure && !reason));

  const submit = async () => {
    if (!ready || !confirmed || command.busy) return;
    if (command.retry) await command.retry();
    else if (review)
      await command.publish({
        request: publicationRequest(review.data, review.materials),
        etag: review.etag,
      });
  };

  return (
    <>
      {header}
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5">
        {loading ? (
          <Skeleton className="h-40 w-full" />
        ) : failure ? (
          <LoadError
            error={isValidationError(failure) ? failure.message : failure}
            onRetry={reload}
          />
        ) : review ? (
          <>
            {boardProblem ? <p role="alert">{boardProblem}</p> : null}
            <ReviewItems
              review={review}
              changedItems={shown?.changed ?? []}
              problemsByItem={problemsByItem}
              onReload={reload}
            />
          </>
        ) : null}
      </div>
      <DialogFooter variant="bordered" className="shrink-0 flex-col sm:flex-col">
        {command.error ? (
          <p role="alert" className="text-error text-sm">
            {command.error}
          </p>
        ) : null}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          {reason ? <p className="text-sm">{reason}</p> : null}
          {ready ? (
            <label className="flex cursor-pointer items-start gap-3 text-sm">
              <input
                className="accent-primary mt-0.5 size-4 shrink-0"
                type="checkbox"
                disabled={command.busy}
                checked={confirmed}
                onChange={(event) => {
                  const checked = event.target.checked;
                  setConsent(checked ? (command.retry ? 'retry' : 'publish') : undefined);
                  if (checked && shown && !command.retry) setShown({ ...shown, changed: [] });
                }}
              />
              {command.retry
                ? 'I have reviewed the original submission. Publish retries it without later changes.'
                : 'I have reviewed the text, citations, sources and warnings of every item.'}
            </label>
          ) : null}
          <div className="flex shrink-0 justify-end gap-2 sm:ml-auto">
            {command.conflict && !loading ? (
              <Button variant="outline" onClick={reload}>
                Reload
              </Button>
            ) : null}
            <DialogClose asChild>
              <Button variant="outline" disabled={command.busy}>
                Cancel
              </Button>
            </DialogClose>
            <Button
              disabled={!ready || !confirmed || command.busy}
              onClick={() => {
                submit().catch((failure: unknown) => toast.error(getApiErrorMessage(failure)));
              }}
            >
              {command.busy ? 'Publishing…' : 'Publish'}
            </Button>
          </div>
        </div>
      </DialogFooter>
    </>
  );
}

type PublicationDialogProps = {
  boardId: string;
  title: string;
  disabled: boolean;
  describedBy?: string;
};

export function PublicationDialog(props: PublicationDialogProps) {
  const { scopeKey } = useCurrentUser();
  return <ScopedPublicationDialog key={`${scopeKey}:${props.boardId}`} {...props} />;
}

function ScopedPublicationDialog({
  boardId,
  title,
  disabled,
  describedBy,
}: PublicationDialogProps) {
  const [open, setOpen] = useState(false);
  const command = useReportCommand(boardId);
  const capabilities = useSessionCapabilities();
  if (capabilities.isLoading || !capabilities.enabled('reports')) return null;
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!command.busy) {
          setOpen(next);
          if (!next && command.receipt) command.reset();
        }
      }}
    >
      <DialogTrigger asChild>
        <Button disabled={disabled && !command.retry} aria-describedby={describedBy}>
          Publish
        </Button>
      </DialogTrigger>
      <DialogContent
        variant="flush"
        className="flex max-h-[90dvh] flex-col overflow-hidden sm:max-w-3xl"
      >
        {open ? (
          <PublicationReview
            boardId={boardId}
            title={title}
            disabled={disabled}
            command={command}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
