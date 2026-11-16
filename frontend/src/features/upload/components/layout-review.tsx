'use client';

import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { isAPIError } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';
import {
  type LayoutFields,
  PreviewBoundRefusalSchema,
  type SourceFileRefusal,
} from '@/lib/validation/source-files.schema';
import { useLayoutReview } from '../hooks/use-layout-review';
import { type LayoutDraft, previewSpan, sampleSpan, timeColumns } from '../lib/layout-answers';
import { splitLayout } from '../lib/layout-split';
import { LayoutReviewCells } from './layout-review-cells';
import { LayoutRefusalAlert, LayoutReviewPreview } from './layout-review-preview';
import { LayoutReviewQuestion } from './layout-review-question';
import { LayoutReviewSplit } from './layout-review-split';
import { LayoutReviewTable } from './layout-review-table';

const REASON_ID = 'layout-review-reason';

type Review = ReturnType<typeof useLayoutReview>;

function boundRefusal(error: unknown): SourceFileRefusal | null {
  if (!isAPIError(error)) return null;
  const parsed = PreviewBoundRefusalSchema.safeParse(error.body);
  if (!parsed.success) return null;
  const { code, message, ...context } = parsed.data.detail;
  return { code, message, context };
}

function approveReason(review: Review, draft: LayoutDraft): string | null {
  const { preview } = review;
  if (review.choosing !== null) return 'Reading the chosen table…';
  if (!review.tableConfirmed) return 'Choose the table to read.';
  if (draft.unreadable !== null) return `No layout reads the file as “${draft.unreadable}”.`;
  if (draft.profile === null) return 'Answer every question to read the file.';
  if (preview.isError) {
    return boundRefusal(preview.error)
      ? 'The file is too large to preview.'
      : getApiErrorMessage(preview.error);
  }
  if (!preview.data || preview.isPlaceholderData || preview.isFetching) {
    return 'Reading the file under these answers…';
  }
  return preview.data.preview.refusal ? 'The file is refused under these answers.' : null;
}

function ReasonedButton({
  label,
  busy,
  reason,
  onClick,
}: {
  label: string;
  busy: boolean;
  reason: string | null;
  onClick: () => void;
}) {
  const shown = busy ? null : reason;
  return (
    <div className="space-y-2 text-center">
      <Button
        type="button"
        size="lg"
        disabled={busy || reason !== null}
        aria-describedby={shown ? REASON_ID : undefined}
        onClick={onClick}
      >
        {label}
      </Button>
      {shown && (
        <p id={REASON_ID} className="text-muted-foreground text-sm">
          {shown}
        </p>
      )}
    </div>
  );
}

/** Stages a file the plain parser cannot read, asks the proposer's questions and approves one reading. */
export function LayoutReview({
  file,
  timezone,
  busy,
  blockedReason,
  onApprove,
}: {
  file: File;
  timezone: string;
  busy: boolean;
  blockedReason: string | null;
  onApprove: (stagedId: string, profile: LayoutFields) => void;
}) {
  const review = useLayoutReview(file, timezone);
  const { stagedId, inspection, proposal, draft, preview } = review;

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
      <LayoutReviewSplit
        stagedId={stagedId}
        stem={file.name.replace(/\.[^.]+$/, '')}
        profile={review.splitting}
        timezone={timezone || null}
        onBack={() => review.split(null)}
      />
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
      <Alert variant="error" className="mt-6">
        <AlertDescription>{getApiErrorMessage(inspection.error)}</AlertDescription>
      </Alert>
    );
  }
  const { sample, refusal } = inspection.data;
  const table = <LayoutReviewTable review={review} inspection={inspection.data} />;
  if (proposal === null || draft === null) {
    return (
      <div className="mt-6 space-y-5">
        {table}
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
  const header = sample[0];
  const spanOf = (column: number) =>
    (current && previewSpan(current.preview.series, column, draft.fields)) ??
    sampleSpan(sample, column, draft.fields);
  const settled = approveReason(review, draft);
  const reason = blockedReason ?? settled;
  const splitProfile = current && settled === null ? splitLayout(current.profile) : null;
  const previewBound = draft.profile && preview.isError ? boundRefusal(preview.error) : null;
  return (
    <section aria-labelledby="layout-review-heading" className="mt-6 space-y-5">
      <h3 id="layout-review-heading" className="text-lg font-medium">
        Review the layout
      </h3>
      {table}
      <LayoutReviewCells
        sample={sample}
        headerRow={inspection.data.header_row}
        unitsRow={header && draft.fields.units === 'row_below_header' ? header.row + 1 : null}
        timeColumns={timeColumns(draft, proposal)}
      />
      {review.tableConfirmed &&
        proposal.questions
          .filter((question) => question.kind !== 'table')
          .map((question) => (
            <LayoutReviewQuestion
              key={question.id}
              question={question}
              header={header?.cells ?? []}
              answers={review.answers}
              onAnswer={review.answer}
              spanOf={spanOf}
            />
          ))}
      {draft.profile && preview.data && (
        <LayoutReviewPreview
          preview={preview.data.preview}
          zone={timezone}
          stale={current === null || preview.isFetching || review.choosing !== null}
        />
      )}
      {previewBound && <LayoutRefusalAlert title="Too large to preview" refusal={previewBound} />}
      <ReasonedButton
        label={busy ? 'Approving…' : 'Approve'}
        busy={busy}
        reason={reason}
        onClick={() => {
          if (current) onApprove(stagedId, current.profile);
        }}
      />
      {splitProfile && (
        <div className="text-center">
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={() => review.split(splitProfile)}
          >
            Split into runs
          </Button>
        </div>
      )}
    </section>
  );
}
