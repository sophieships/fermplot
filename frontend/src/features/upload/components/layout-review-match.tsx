import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { useSourceProfileRevision } from '@/hooks/use-source-profile-revision';
import type { SourceProfileMatch } from '@/lib/api/endpoints/source-files';
import type { FileKind } from '@/lib/api/endpoints/upload';
import { formatTimestampIn } from '@/lib/format-timestamp';
import { useCurrentUser } from '@/providers/auth-provider';
import { fileKindOf } from '../hooks/use-profile-approval';
import { previewOptions } from '../hooks/use-rule-preview';
import { asRecord } from '../lib/layout-answers';
import { boundRefusal, previewReason, ReasonedButton } from './layout-review-approve';
import { LayoutRefusalAlert, LayoutReviewPreview } from './layout-review-preview';

function matchLabel(match: SourceProfileMatch): string {
  const label = `${match.profile.name}, revision ${match.profile.revision.revision_number}`;
  const sheet = match.next_revision
    ? asRecord(match.next_revision.layout.container)?.sheet
    : match.sheet;
  return typeof sheet === 'string' ? `${label}, sheet ${sheet}` : label;
}

function NewHeaders({ match }: { match: SourceProfileMatch }) {
  return (
    match.new.length > 0 && (
      <span className="text-muted-foreground block text-xs">New: {match.new.join(', ')}</span>
    )
  );
}

/** Offer a single matching profile or ask the user to choose among several. */
export function LayoutReviewMatch({
  matches,
  ambiguousDate,
  action,
  busy,
  blockedReason,
  stagedId,
  timezone,
  onUpload,
  onExtend,
  onReview,
}: {
  matches: readonly SourceProfileMatch[];
  ambiguousDate: boolean;
  action: string;
  busy: boolean;
  blockedReason: string | null;
  stagedId: string;
  timezone: string;
  onUpload: (revisionId: string, kind: FileKind) => void;
  onExtend: (profile: SourceProfileMatch['profile']) => void;
  onReview: () => void;
}) {
  const [only] = matches.length === 1 ? matches : [];
  const [picked, setPicked] = useState<SourceProfileMatch | null>(only ?? null);
  const exact = (picked ?? matches[0])?.kind === 'exact';
  const { scopeKey } = useCurrentUser();
  const profile = exact ? picked?.profile : undefined;
  const revision = useSourceProfileRevision(profile?.id, profile?.revision.id);
  const selected = asRecord(revision.data?.layout.series)?.select;
  const preview = useQuery(
    previewOptions(
      scopeKey,
      stagedId,
      revision.data?.layout ?? null,
      revision.data?.channels ?? {},
      timezone || null
    )
  );
  const columns = revision.data?.layout.columns;
  const formats = Array.isArray(columns)
    ? columns.map((c) => asRecord(asRecord(c)?.time)?.format)
    : [];
  const order = formats.find(
    (f) => typeof f === 'string' && /^(?:[dm] |dd|mm|day|month|year)/.test(f)
  );
  const first = preview.data?.preview.series[0]?.first.ts_utc;
  const last = preview.data?.preview.series[0]?.last.ts_utc;
  const failed = [revision, preview].find((query) => query.isError);
  const bound = boundRefusal(failed?.error);
  const reason = !picked
    ? 'Choose a profile.'
    : !exact || (revision.isSuccess && bound)
      ? null
      : revision.isError
        ? 'Retry loading the profile.'
        : previewReason({ preview, unitMissing: null });

  function takeMatch() {
    if (picked && !exact) onExtend(picked.profile);
    else if (profile && revision.data)
      onUpload(profile.revision.id, fileKindOf(revision.data.layout));
  }

  const review = matches.some((match) => match.kind === 'series_review');
  const heading = review
    ? 'Review profile'
    : exact
      ? 'Matching profile'
      : 'Partly matching profile';
  return (
    <section aria-labelledby="layout-match-heading" className="mt-6 space-y-4">
      <h3 id="layout-match-heading" className="text-lg font-medium">
        {matches.length > 1 ? `${heading}s` : heading}
      </h3>
      {only ? (
        <p className="text-sm">
          {matchLabel(only)}
          <NewHeaders match={only} />
        </p>
      ) : (
        <fieldset className="space-y-1.5">
          <legend className="sr-only">Profile</legend>
          {matches.map((match) => (
            <label key={match.profile.id} className="flex items-start gap-2 text-sm">
              <input
                type="radio"
                name="layout-match"
                checked={picked?.profile.id === match.profile.id}
                onChange={() => setPicked(match)}
                className="accent-primary mt-1"
              />
              <span>
                {matchLabel(match)}
                <NewHeaders match={match} />
              </span>
            </label>
          ))}
        </fieldset>
      )}
      {ambiguousDate && typeof order === 'string' && first && last && (
        <p className="text-warning text-sm">
          This file allows more than one date order. The saved layout uses{' '}
          {order.startsWith('d') ? 'day' : order.startsWith('m') ? 'month' : 'year'} first.{' '}
          {formatTimestampIn(first, timezone || 'UTC')} –{' '}
          {formatTimestampIn(last, timezone || 'UTC')}
        </p>
      )}
      {typeof selected === 'string' && (
        <div className="text-sm font-medium break-words">Selected series: {selected}</div>
      )}
      {bound ? (
        <LayoutRefusalAlert title="Too large to preview" refusal={bound} />
      ) : failed ? (
        <LoadError error={failed.error} onRetry={() => void failed.refetch()} />
      ) : preview.data ? (
        <LayoutReviewPreview
          preview={preview.data.preview}
          loadOmissions={preview.data.loadOmissions}
          zone={timezone}
          stale={preview.isFetching}
        />
      ) : null}
      <ReasonedButton
        label={
          exact ? (busy ? 'Uploading…' : action) : review ? 'Review columns' : 'Review new columns'
        }
        busy={busy}
        reason={blockedReason ?? reason}
        onClick={takeMatch}
      />
      <div className="text-center">
        <Button type="button" variant="outline" disabled={busy} onClick={onReview}>
          {preview.data?.preview.refusal?.code === 'clock_review_required'
            ? 'Review instrument clock'
            : 'New profile'}
        </Button>
      </div>
    </section>
  );
}
