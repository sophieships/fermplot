'use client';

import Link from 'next/link';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import { authorshipLabel, authorshipNote } from '@/features/boards/lib/board-display';
import { BoardItemEvidence } from '@/features/boards/components/board-item-evidence';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { reportsAPI } from '@/lib/api/endpoints/reports';
import {
  ACKNOWLEDGEMENT_SUBJECTS,
  type AcknowledgementSubject,
} from '@/lib/validation/reports.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { usePublicationReview } from '../hooks/use-publication-review';
import { useReportCommand } from '../hooks/use-report-command';
import { coherenceByItem, publicationRequest } from '../lib/publication-review';

const LABELS: Record<AcknowledgementSubject, string> = {
  narrative: 'I have reviewed the narrative and its current or older evidence citations.',
  sources_and_quality: 'I have reviewed the sources, quality policies and missing results.',
  warnings: 'I have reviewed every warning shown for this edition.',
  pins: 'I have reviewed the exact versions, evidence pins, captions and edition layout to freeze.',
};
const RENDER = {
  width: 1024,
  height: 320,
  locale: 'en-US',
  timeZone: 'UTC',
  profile: 'publication-v1',
};

function PublicationReview({
  boardId,
  command,
}: {
  boardId: string;
  command: ReturnType<typeof useReportCommand>;
}) {
  const query = usePublicationReview(boardId);
  const [checked, setChecked] = useState<AcknowledgementSubject[]>([]);
  const capabilities = useSessionCapabilities();
  const review = query.data;
  const coherence = review ? coherenceByItem(review.materials) : [];
  const allowed =
    !capabilities.isLoading && !capabilities.error && capabilities.can('reports.publish');
  const reload = async () => {
    setChecked([]);
    await query.refetch();
  };
  const [reviewedAgain, setReviewedAgain] = useState(false);
  const needsReview = command.reviewRequired && !reviewedAgain;
  if (command.receipt?.result.kind === 'report_publication')
    return (
      <div role="status" className="space-y-3">
        <p>Edition published. Receipt {command.receipt.receipt_id}.</p>
        <Link className="text-primary underline" href={`/reports/${command.receipt.result.id}`}>
          Open frozen edition
        </Link>
      </div>
    );
  return (
    <div className="space-y-5">
      {query.isPending || query.isFetching ? (
        <Skeleton className="h-40 w-full" />
      ) : query.error ? (
        <div role="alert">
          <p>The publication review could not be loaded.</p>
          <Button onClick={() => void reload()}>Retry review</Button>
        </div>
      ) : review ? (
        <>
          <p className="text-sm">
            {review.data.board.title} · board revision {review.data.board.record_revision}. This
            edition will use full-width items in a continuous document. Board grid spans are not
            transferred.
          </p>
          <p className="text-muted-foreground text-sm">
            Nothing is refreshed during publication. The server checks freshness and shared
            revisions again before freezing the edition.
          </p>
          {review.data.items.length === 0 ? (
            <p role="alert">This board has no items to publish.</p>
          ) : null}
          {review.data.board.mode !== 'document' || review.data.board.state !== 'active' ? (
            <p role="alert">Only an active document board can be published.</p>
          ) : null}
          {review.data.items.map((item, index) => {
            const materialization = review.materials[index];
            const conflicts = coherence[index];
            const author = review.narrativeVersions[index]?.author;
            const freshness = materialization.freshness;
            const sources = materialization.input_manifest.dependencies.filter(
              (edge) => edge.edge_kind === 'data_source'
            );
            return (
              <section
                key={item.item_key}
                aria-label={`Review ${item.title}`}
                className="space-y-3 border-t pt-4 [overflow-wrap:anywhere]"
              >
                <h3 className="font-medium">
                  {index + 1}. {item.title}
                </h3>
                {author ? (
                  <div className="text-sm">
                    <p>
                      {author.actor_name} ·{' '}
                      {authorshipLabel(
                        author.principal_type === 'user' ? 'human' : 'agent',
                        author
                      )}
                    </p>
                    {authorshipNote(author) ? <p>{authorshipNote(author)}</p> : null}
                  </div>
                ) : null}
                <p className="text-sm">
                  Data: {freshness.data_state} · definition: {freshness.definition_state} ·
                  renderer: {freshness.render_state}
                </p>
                <p className="text-sm">
                  {conflicts.length
                    ? `Incoherent revisions: ${conflicts.join(', ')}`
                    : 'Coherent with the reviewed items'}
                </p>
                {freshness.reasons.length ? (
                  <p className="text-sm">Freshness reasons: {freshness.reasons.join(', ')}</p>
                ) : null}
                <dl className="space-y-1 break-all text-xs">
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
                    <div key={name}>
                      <dt className="text-muted-foreground">{name}</dt>
                      <dd>{value}</dd>
                    </div>
                  ))}
                </dl>
                {item.caption ? <p className="text-sm">Caption: {item.caption}</p> : null}
                {item.kind === 'markdown:v1' && item.citations.length === 0 ? (
                  <p className="text-sm">
                    No evidence citations. This is authored text, not a calculated fact.
                  </p>
                ) : null}
                <ul className="space-y-1 break-all text-sm">
                  {item.citations.map((citation) => (
                    <li key={citation.evidence_item_key}>
                      {citation.state === 'older'
                        ? 'Cites older evidence'
                        : 'Cites current evidence'}
                      : {citation.evidence_item_key} · {citation.materialization_id}
                    </li>
                  ))}
                </ul>
                <ul className="space-y-1 break-all text-sm" aria-label="Sources">
                  {sources.map((source, sourceIndex) => (
                    <li key={sourceIndex}>
                      Source {source.data_source_id}:{' '}
                      {source.source_sha256 ??
                        'Unverified — no retained checksum; publication will be refused.'}
                    </li>
                  ))}
                </ul>
                {materialization.warnings.length ? (
                  <ul className="list-disc pl-5 text-sm" aria-label="Publication warnings">
                    {materialization.warnings.map((warning, warningIndex) => (
                      <li key={warningIndex}>{warning.message}</li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-muted-foreground text-sm">No captured warnings.</p>
                )}
                <details>
                  <summary className="cursor-pointer py-2 text-sm font-medium">
                    Review evidence, source and quality details
                  </summary>
                  <BoardItemEvidence
                    result={{ data: materialization, isPending: false, error: null }}
                    title={item.title}
                    render={RENDER}
                  />
                </details>
              </section>
            );
          })}
          <fieldset
            disabled={command.busy || needsReview}
            className="space-y-3 border-t pt-4 [overflow-wrap:anywhere]"
          >
            <legend className="font-medium">Acknowledge this review</legend>
            {ACKNOWLEDGEMENT_SUBJECTS.map((subject) => (
              <label key={subject} className="flex cursor-pointer items-start gap-3 text-sm">
                <input
                  className="mt-1 size-4 shrink-0 accent-primary"
                  type="checkbox"
                  checked={checked.includes(subject)}
                  onChange={(event) =>
                    setChecked(
                      event.target.checked
                        ? [...checked, subject]
                        : checked.filter((value) => value !== subject)
                    )
                  }
                />
                {LABELS[subject]}
              </label>
            ))}
          </fieldset>
        </>
      ) : null}
      {command.error ? (
        <p role="alert" className="text-error text-sm">
          {command.error}
        </p>
      ) : null}
      {needsReview ? (
        <Button
          variant="outline"
          onClick={async () => {
            await reload();
            setReviewedAgain(true);
          }}
        >
          Reload and re-review
        </Button>
      ) : null}
      {!allowed ? (
        <p className="text-sm">
          Publishing requires Reports to be available and your own scientist session.
        </p>
      ) : null}
      <Button
        disabled={
          !allowed ||
          !review ||
          query.isFetching ||
          !!query.error ||
          checked.length !== 4 ||
          command.busy ||
          needsReview ||
          review.data.board.mode !== 'document' ||
          review.data.board.state !== 'active' ||
          review.data.items.length === 0
        }
        onClick={async () => {
          if (!review) return;
          setReviewedAgain(false);
          const request = publicationRequest(review.data, review.materials);
          await command.run(['publish', boardId, review.etag, request], (key) =>
            reportsAPI.publish(boardId, request, key, review.etag)
          );
        }}
      >
        {command.busy ? 'Publishing…' : 'Publish edition'}
      </Button>
    </div>
  );
}

export function PublicationDialog({ boardId, disabled }: { boardId: string; disabled: boolean }) {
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
        <Button disabled={disabled}>Publish</Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Review frozen edition</DialogTitle>
          <DialogDescription>
            Review every item and acknowledge the evidence before publishing an immutable edition.
          </DialogDescription>
        </DialogHeader>
        {open ? <PublicationReview key={scopeKey} boardId={boardId} command={command} /> : null}
      </DialogContent>
    </Dialog>
  );
}
