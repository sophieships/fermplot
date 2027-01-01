import { lazy, Suspense } from 'react';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import type { LayoutQuestion } from '@/lib/api/endpoints/source-files';
import type { FileKind } from '@/lib/api/endpoints/upload';
import type { SavedLayout } from '../hooks/source-review';
import { useLayoutReview } from '../hooks/use-layout-review';
import { fileKindOf, useProfileApproval } from '../hooks/use-profile-approval';
import {
  applies,
  type LayoutDraft,
  previewSpan,
  questionHeading,
  sampleSpan,
  timeColumns,
} from '../lib/layout-answers';
import { skippedSheets, splitLayout, splitSheets } from '../lib/layout-split';
import type { ReviewFile } from '../lib/upload-destination';
import { ControllerClockQuestion } from './controller-clock-question';
import { LayoutDefaults } from './layout-defaults';
import { LayoutOmissions } from './layout-omissions';
import { boundRefusal, CommandError, previewReason, ReasonedButton } from './layout-review-approve';
import { LayoutReviewCells } from './layout-review-cells';
import { LayoutReviewMatch } from './layout-review-match';
import { LayoutRefusalAlert, LayoutReviewPreview } from './layout-review-preview';
import { LayoutReviewQuestion } from './layout-review-question';
import { ruleControls } from './layout-review-rules';
import { LayoutReviewTable } from './layout-review-table';
import { LazyLayoutReviewExtend } from './lazy-layout-review-extend';
import { SourceReviewProgress } from './source-review-progress';

const LibraryReview = lazy(() => import('./library-review'));
const LayoutReviewSplit = lazy(() =>
  import('./layout-review-split').then((module) => ({ default: module.LayoutReviewSplit }))
);

const NAME_ID = 'layout-profile-name';
const NAME_CHARS = 255;

type Review = ReturnType<typeof useLayoutReview>;

function missingTime(question: LayoutQuestion) {
  return (
    question.kind === 'time_column' &&
    question.options.length === 1 &&
    question.options[0].id === 'none'
  );
}

function approveReason(review: Review, draft: LayoutDraft, name: string): string | null {
  if (review.choosing !== null) return 'Reading the chosen table…';
  if (draft.unknownQuestion) return 'Unknown layout question';
  if (!review.tableConfirmed) return 'Choose the table to read.';
  if (review.proposal?.questions.some(missingTime))
    return 'No time column recognized. Check the header row or upload a copy with elapsed hours in a column named Time (h).';
  if (draft.unreadable !== null)
    return `Cannot use “${draft.unreadable}”. Choose another option or edit the file.`;
  if (draft.profile === null) return 'Answer every question to read the file.';
  return previewReason(review.rules) ?? (name.trim() ? null : 'Name the profile.');
}

type ReviewProps = {
  onLeaveOut: () => void;
  lastReading?: string | null;
  file: ReviewFile | SavedLayout;
  existingId?: string;
  dropRuns?: ReadonlyMap<string, { id: string; name: string }>;
  onSplit?: (id: string) => void;
  timezone: string;
  busy: boolean;
  blockedReason: string | null;
  onUpload: (stagedId: string, revisionId: string, fileKind: FileKind) => void;
};

/**
 * Stages a file the plain parser cannot read and uploads it under a profile revision: one
 * it matches, one extending a partial match, or a new profile's, approved here.
 */
export function LayoutReview(props: ReviewProps) {
  const review = useLayoutReview(props.file, props.timezone, props.existingId);
  return (
    <>
      {review.stagedId && <SourceReviewProgress id={review.stagedId} />}
      <ReviewBody review={review} {...props} />
    </>
  );
}

function ReviewBody({ review, ...props }: ReviewProps & { review: Review }) {
  const {
    onLeaveOut,
    lastReading,
    file,
    timezone,
    busy,
    blockedReason,
    onUpload,
    existingId,
    dropRuns,
    onSplit,
  } = props;
  const { stagedId, inspection, proposal, draft, preview } = review;
  const approval = useProfileApproval(stagedId, review.setName);
  const stem = file.name.replace(/\.[^.]+$/, '');
  const { name, setName } = review;
  const working = busy || approval.busy;

  if (stagedId === null) {
    return (
      <div className="mt-6 space-y-3">
        <ReasonedButton
          label={review.staging ? 'Staging…' : 'Review layout'}
          busy={review.staging}
          reason={blockedReason}
          onClick={() => void review.stage()}
        />
        {review.stageError && (
          <Alert variant="error">
            <AlertDescription>{review.stageError}</AlertDescription>
          </Alert>
        )}
      </div>
    );
  }
  if (review.splitting !== null) {
    return (
      <Suspense fallback={<Skeleton className="mt-6 h-40 w-full" />}>
        <LayoutReviewSplit
          stagedId={stagedId}
          stem={stem}
          profile={review.splitting.profile}
          timezone={timezone || null}
          recovery={{
            recovering: review.splitting.recovering,
            questions: proposal?.questions.filter((q) => q.kind === 'sample_result'),
            dropRuns,
            onSplit,
            retainStage: review.retainStage,
            releaseStage: review.releaseStage,
          }}
          onBack={() => review.split(null)}
        />
      </Suspense>
    );
  }
  if (inspection.isPending) return <Skeleton className="mt-6 h-40 w-full" />;
  if (inspection.isError) {
    const bound = boundRefusal(inspection.error);
    return bound ? (
      <div className="mt-6">
        <LayoutRefusalAlert title="Too large to preview" refusal={bound} />
      </div>
    ) : (
      <div className="mt-6">
        <LoadError error={inspection.error} onRetry={() => void inspection.refetch()} />
      </div>
    );
  }
  const { sample, refusal, channels } = inspection.data;
  const { opened } = review;
  const extending = opened !== null && 'extend' in opened;
  const requireSheet = extending && inspection.data.sheets.length > 1 && !review.choice.sheet;
  const table = (
    <LayoutReviewTable review={review} inspection={inspection.data} requireSheet={requireSheet} />
  );
  if (review.library?.length) {
    return (
      <Suspense fallback={<Skeleton className="h-40" />}>
        <LibraryReview
          items={review.library}
          stagedId={stagedId}
          timezone={timezone}
          busy={busy}
          blockedReason={blockedReason}
          onUpload={onUpload}
          onReview={() => review.route('new')}
        />
      </Suspense>
    );
  }
  if (extending) {
    const { match, extend } = opened;
    const next = match?.next_revision;
    const reason = review.choosing
      ? 'Reading the chosen table…'
      : requireSheet
        ? 'Choose a sheet.'
        : !next
          ? 'Choose a table that matches this profile.'
          : null;
    return (
      <Suspense fallback={<Skeleton className="mt-6 h-40 w-full" />}>
        <LazyLayoutReviewExtend
          key={JSON.stringify([stagedId, extend.revision.id, review.choice])}
          reviewSeries={match?.kind === 'series_review'}
          sampleOrder={next?.sample_order}
          tableChoice={review.choice}
          stagedId={stagedId}
          profile={extend}
          layout={next?.layout ?? null}
          kept={next?.channels ?? {}}
          editable={match?.new ?? []}
          timezone={timezone}
          channels={channels}
          busy={busy}
          blockedReason={blockedReason ?? reason}
          approval={approval}
          onApproved={(revisionId, kind) => onUpload(stagedId, revisionId, kind)}
          onReview={() => review.route('new')}
        >
          {inspection.data.sheets.length > 0 && table}
          {match?.time_unit_changes?.map((change) => (
            <p className="text-sm" key={change}>
              {change} Approve a new revision to use the file’s time unit.
            </p>
          ))}
          {refusal && (
            <LayoutRefusalAlert title="This sheet cannot be reviewed" refusal={refusal} />
          )}
        </LazyLayoutReviewExtend>
      </Suspense>
    );
  }
  if (opened) {
    return (
      <LayoutReviewMatch
        matches={opened.offer}
        ambiguousDate={proposal?.questions.some((q) => q.kind === 'date_order') ?? false}
        action={existingId ? 'Use layout' : 'Upload'}
        busy={working}
        blockedReason={blockedReason}
        stagedId={stagedId}
        timezone={timezone}
        onUpload={(revisionId, kind) => onUpload(stagedId, revisionId, kind)}
        onExtend={review.route}
        onReview={() => review.route('new')}
      />
    );
  }
  if (proposal === null || draft === null) {
    return (
      <div className="mt-6 space-y-5">
        {table}
        {review.unknownContainer && (
          <div className="text-center">
            <Button type="button" size="lg" disabled>
              Approve
            </Button>
          </div>
        )}
        {refusal && (
          <LayoutRefusalAlert
            title={
              inspection.data.sheets.length > 0
                ? 'This sheet cannot be reviewed'
                : 'This file cannot be reviewed'
            }
            refusal={refusal}
          />
        )}
      </div>
    );
  }

  const current = preview.data && !preview.isPlaceholderData ? preview.data : null;
  const stale = current === null || preview.isFetching || review.choosing !== null;
  const header = sample[0];
  const spanOf = (column: number) =>
    (current && previewSpan(current.preview.series, column, draft.fields)) ??
    sampleSpan(sample, column, draft.fields);
  const settled = approveReason(review, draft, name);
  const reason = blockedReason ?? settled;
  const sheets = current && settled === null ? splitSheets(current.profile, inspection.data) : null;
  const splitProfile =
    sheets ?? (current && settled === null ? splitLayout(current.profile) : null);
  const previewBound = draft.profile && preview.isError ? boundRefusal(preview.error) : null;
  const approveNew = async (shown: NonNullable<typeof current>) => {
    const revisionId = await approval.approve(
      { name: name.trim() },
      { layout: shown.profile, channels: shown.channels, timezone: timezone || null },
      shown.preview.preview_digest
    );
    if (!revisionId) return;
    const kind = fileKindOf(shown.profile);
    onUpload(stagedId, revisionId, kind);
  };
  return (
    <section aria-labelledby="layout-review-heading" className="mt-6 space-y-5">
      <h3 id="layout-review-heading" className="text-lg font-medium">
        Review the layout
      </h3>
      {table}
      <LayoutReviewCells
        sample={sample}
        across={
          typeof draft.fields['header.across'] === 'number'
            ? draft.fields['header.across']
            : undefined
        }
        headerRow={inspection.data.header_row}
        unitsRow={header && draft.fields.units === 'row_below_header' ? header.row + 1 : null}
        unreadRows={new Set(stale ? [] : current?.preview.accounting?.unread_row_numbers)}
        unreadSample={stale ? [] : (current?.preview.accounting?.unread_sample ?? [])}
        blocks={stale ? [] : current?.preview.accounting?.block_sample}
        timeColumns={timeColumns(draft, proposal)}
      />
      {review.tableConfirmed && (
        <LayoutDefaults
          proposal={proposal}
          header={header?.cells ?? []}
          answers={review.answers}
          onAnswer={review.answer}
        />
      )}
      {proposal.questions
        .filter(
          (question) =>
            question.kind !== 'table' &&
            applies(question, draft.fields) &&
            (question.options[0]?.id !== 'unplaced' || !!draft.fields.series) &&
            !missingTime(question) &&
            (review.tableConfirmed || questionHeading(question.kind) === undefined)
        )
        .map((question) => (
          <LayoutReviewQuestion
            key={question.id}
            question={question}
            header={header?.cells ?? []}
            answers={review.answers}
            onAnswer={(key, id) => {
              const target = question.options.find((option) => option.id === id)?.table;
              if (
                target &&
                (id === 'down' ||
                  (id.startsWith('rows') && target.header_row !== inspection.data?.header_row))
              )
                review.choose({ sheet: target.sheet ?? null, headerRow: target.header_row });
              else review.answer(key, id);
            }}
            spanOf={spanOf}
          />
        ))}
      <LayoutOmissions
        file={file.name}
        fields={draft.fields}
        accounting={stale ? undefined : current?.preview.accounting}
      />
      {review.decision && (
        <Button type="button" variant="outline" disabled={working} onClick={review.resetClock}>
          Change clock answer
        </Button>
      )}
      {current?.preview.refusal?.code === 'clock_review_required' &&
      current.profile.target !== 'samples' ? (
        <ControllerClockQuestion
          lastReading={lastReading}
          timezone={timezone}
          key={current.preview.preview_digest}
          sha256={current.preview.sha256}
          context={current.preview.refusal.context}
          busy={working || stale}
          onReview={review.reviewClock}
          onLeaveOut={onLeaveOut}
        />
      ) : (
        draft.profile &&
        preview.data && (
          <LayoutReviewPreview
            preview={preview.data.preview}
            loadOmissions={preview.data.loadOmissions}
            zone={timezone}
            stale={stale}
            rule={ruleControls(review.rules, channels, working)}
          />
        )
      )}
      {previewBound ? (
        <LayoutRefusalAlert title="Too large to preview" refusal={previewBound} />
      ) : draft.profile && preview.isError ? (
        <LoadError error={preview.error} onRetry={() => void preview.refetch()} />
      ) : null}
      <div className="mx-auto max-w-sm space-y-1.5">
        <Label htmlFor={NAME_ID}>Profile name</Label>
        <Input
          id={NAME_ID}
          value={name}
          maxLength={NAME_CHARS}
          disabled={working || approval.profileCreated}
          onChange={(event) => setName(event.target.value)}
        />
      </div>
      <ReasonedButton
        label={working ? 'Approving…' : 'Approve'}
        busy={working}
        reason={reason}
        onClick={() => current && void approveNew(current)}
      />
      <CommandError error={approval.error} />
      {splitProfile && (
        <div className="text-center">
          <Button
            type="button"
            variant="outline"
            disabled={working}
            onClick={() => review.split(splitProfile)}
          >
            {sheets ? 'Assign matching sheets to runs' : 'Split into runs'}
          </Button>
          {sheets &&
            skippedSheets(sheets, inspection.data).map(({ name, reason }) => (
              <p key={name} className="text-sm text-muted-foreground">
                Left out · {name} · {reason}
              </p>
            ))}
        </div>
      )}
    </section>
  );
}
