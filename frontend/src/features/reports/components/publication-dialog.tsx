'use client';

import Link from 'next/link';
import { Fragment, useMemo, useState } from 'react';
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
import { authorshipLabel, authorshipNote } from '@/features/boards/lib/board-display';
import { BoardItemEvidence } from '@/features/boards/components/board-item-evidence';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { reportsAPI } from '@/lib/api/endpoints/reports';
import { isValidationError } from '@/lib/api/errors';
import type { StatusMeta } from '@/lib/status';
import { PUBLICATION_RENDER_OPTIONS } from '@/lib/validation/reports.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { usePublicationReview } from '../hooks/use-publication-review';
import { useReportCommand } from '../hooks/use-report-command';
import {
  coherenceByItem,
  itemProblems,
  publicationRequest,
  sizeProblem,
  sourceSummary,
  type PublicationProblem,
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

function loadFailure(error: unknown): string {
  return isValidationError(error) ? error.message : 'The board could not be loaded.';
}

function statusOf(problems: readonly PublicationProblem[]): StatusMeta {
  if (problems.some((problem) => problem.blocks)) return BLOCKED;
  return problems.length ? CHECK : READY;
}

function Digest({ value }: { value: string }) {
  return (
    <code className="font-mono" title={value}>
      {value.slice(0, 12)}
    </code>
  );
}

function TechnicalDetails({ review }: { review: PublicationReviewData }) {
  return (
    <details className="border-t pt-4">
      <summary className="cursor-pointer text-sm font-medium">Technical details</summary>
      <div className="mt-3 space-y-4 text-xs">
        <p>Board revision {review.data.board.record_revision}</p>
        {review.data.items.map((item, index) => {
          const materialization = review.materials[index];
          const sources = materialization.input_manifest.dependencies.filter(
            (edge) => edge.edge_kind === 'data_source'
          );
          return (
            <section key={item.item_key} aria-label={`Technical details of ${item.title}`}>
              <h4 className="font-medium">
                {index + 1}. {item.title}
              </h4>
              <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 font-mono break-all">
                {Object.entries({
                  'Item key': item.item_key,
                  Artifact: item.artifact_id,
                  Version: materialization.version_id,
                  Materialization: materialization.id,
                  Payload: materialization.payload_hash,
                  'Input vector': materialization.input_vector_hash,
                  Presentation: materialization.presentation_hash,
                  'Input manifest': materialization.input_manifest.id,
                }).map(([name, value]) => (
                  <Fragment key={name}>
                    <dt className="text-muted-foreground font-sans">{name}</dt>
                    <dd>{value}</dd>
                  </Fragment>
                ))}
              </dl>
              {item.citations.length ? (
                <>
                  <h5 className="text-muted-foreground mt-2">Citations</h5>
                  <ul className="mt-1 space-y-1 font-mono break-all" aria-label="Citations">
                    {item.citations.map((citation) => (
                      <li key={citation.evidence_item_key}>
                        {citation.evidence_item_key} · {citation.materialization_id}
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
              {sources.length ? (
                <>
                  <h5 className="text-muted-foreground mt-2">Source files</h5>
                  <ul className="mt-1 space-y-1 font-mono" aria-label="Source files">
                    {sources.map((source, sourceIndex) => (
                      <li key={sourceIndex}>
                        {source.data_source_id} ·{' '}
                        {source.source_sha256 ? (
                          <Digest value={source.source_sha256} />
                        ) : (
                          <span className="font-sans">no checksum</span>
                        )}
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
            </section>
          );
        })}
      </div>
    </details>
  );
}

function ReviewItems({
  review,
  problemsByItem,
}: {
  review: PublicationReviewData;
  problemsByItem: readonly PublicationProblem[][];
}) {
  return (
    <ol className="space-y-4">
      {review.data.items.map((item, index) => {
        const materialization = review.materials[index];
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
            <details>
              <summary className="cursor-pointer text-sm font-medium">Preview</summary>
              <div className="mt-2">
                <BoardItemEvidence
                  result={{ data: materialization, isPending: false, error: null }}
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
  command,
}: {
  boardId: string;
  command: ReturnType<typeof useReportCommand>;
}) {
  const query = usePublicationReview(boardId);
  const [confirmed, setConfirmed] = useState(false);
  const [reviewedAgain, setReviewedAgain] = useState(false);
  const capabilities = useSessionCapabilities();
  const review = query.data;
  const loading = query.isPending || query.isFetching;
  const allowed =
    !capabilities.isLoading && !capabilities.error && capabilities.can('reports.publish');
  const needsReload = command.conflict && !reviewedAgain;
  const reload = async () => {
    setConfirmed(false);
    const reloaded = await query.refetch();
    if (!reloaded.error) command.reset();
  };

  const problemsByItem = useMemo(() => {
    if (!review) return [];
    const coherence = coherenceByItem(review.materials);
    const titles = new Map(review.data.items.map((item) => [item.item_key, item.title]));
    return review.data.items.map((item, index) =>
      itemProblems(item, review.materials[index], coherence[index], titles)
    );
  }, [review]);

  if (command.receipt?.result.kind === 'report_publication')
    return (
      <>
        <div role="status" className="space-y-3 px-6 py-5">
          <p>Published to Reports.</p>
          <Link className="text-primary underline" href={`/reports/${command.receipt.result.id}`}>
            Open the published report
          </Link>
        </div>
        <DialogFooter className="shrink-0 border-t px-6 py-4">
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
      ? 'This board is archived and cannot be published.'
      : review.data.board.mode !== 'document'
        ? 'Only document boards can be published.'
        : review.data.items.length === 0
          ? 'This board has no items to publish.'
          : sizeProblem(review.materials);
  const failure = query.error ? loadFailure(query.error) : null;
  const reason = loading
    ? null
    : failure
      ? failure
      : !allowed
        ? 'You do not have permission to publish in this workspace.'
        : boardProblem
          ? boardProblem
          : blockers
            ? blockers === 1
              ? '1 problem blocks publishing.'
              : `${blockers} problems block publishing.`
            : needsReload
              ? 'The board changed. Reload it to continue.'
              : null;
  const ready = !!review && !loading && !reason;

  return (
    <>
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5">
        {loading ? (
          <Skeleton className="h-40 w-full" />
        ) : failure ? (
          <div role="alert" className="space-y-3">
            <p>{failure}</p>
            <Button variant="outline" onClick={() => void reload()}>
              Retry
            </Button>
          </div>
        ) : review ? (
          <>
            {boardProblem ? <p role="alert">{boardProblem}</p> : null}
            <ReviewItems review={review} problemsByItem={problemsByItem} />
            <TechnicalDetails review={review} />
          </>
        ) : null}
      </div>
      <DialogFooter className="shrink-0 flex-col gap-3 border-t px-6 py-4 sm:flex-col">
        {command.error ? (
          <p role="alert" className="text-error text-sm">
            {command.error}
          </p>
        ) : null}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          {reason ? (
            <p className="text-sm">{reason}</p>
          ) : ready ? (
            <label className="flex cursor-pointer items-start gap-3 text-sm">
              <input
                className="accent-primary mt-0.5 size-4 shrink-0"
                type="checkbox"
                disabled={command.busy}
                checked={confirmed}
                onChange={(event) => setConfirmed(event.target.checked)}
              />
              I have reviewed the text, citations, sources and warnings of every item.
            </label>
          ) : null}
          <div className="flex shrink-0 justify-end gap-2 sm:ml-auto">
            {needsReload && !loading ? (
              <Button
                variant="outline"
                onClick={async () => {
                  await reload();
                  setReviewedAgain(true);
                }}
              >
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
              onClick={async () => {
                if (!review) return;
                setReviewedAgain(false);
                const request = publicationRequest(review.data, review.materials);
                await command.run(['publish', boardId, review.etag, request], (key) =>
                  reportsAPI.publish(boardId, request, key, review.etag)
                );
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

export function PublicationDialog({
  boardId,
  title,
  disabled,
  describedBy,
}: {
  boardId: string;
  title: string;
  disabled: boolean;
  describedBy?: string;
}) {
  const [open, setOpen] = useState(false);
  const command = useReportCommand();
  const capabilities = useSessionCapabilities();
  const { scopeKey } = useCurrentUser();
  if (capabilities.isLoading || capabilities.error || !capabilities.enabled('reports')) return null;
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
        <Button disabled={disabled} aria-describedby={describedBy}>
          Publish
        </Button>
      </DialogTrigger>
      <DialogContent className="flex max-h-[90dvh] flex-col gap-0 overflow-hidden p-0 sm:max-w-3xl">
        <DialogHeader className="shrink-0 border-b px-6 py-5 pr-12">
          <DialogTitle className="leading-snug">Publish {title}</DialogTitle>
          <DialogDescription>
            Publishing saves a fixed copy to Reports. The copy cannot be edited; this board stays
            editable.
          </DialogDescription>
        </DialogHeader>
        {open ? <PublicationReview key={scopeKey} boardId={boardId} command={command} /> : null}
      </DialogContent>
    </Dialog>
  );
}
