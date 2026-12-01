'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import type { SourceProfileMatch } from '@/lib/api/endpoints/source-files';
import { CommandError, ReasonedButton } from './layout-review-approve';

function matchLabel(match: SourceProfileMatch): string {
  const label = `${match.profile.name}, revision ${match.profile.revision.revision_number}`;
  return match.sheet ? `${label}, sheet ${match.sheet}` : label;
}

function NewHeaders({ match }: { match: SourceProfileMatch }) {
  return (
    match.new.length > 0 && (
      <span className="text-muted-foreground block text-xs">New: {match.new.join(', ')}</span>
    )
  );
}

/**
 * The profiles a staged file matches, all exactly or all in part. One match is offered as
 * it is; of several, a person picks one.
 */
export function LayoutReviewMatch({
  matches,
  busy,
  blockedReason,
  error,
  onUse,
  onReview,
}: {
  matches: readonly SourceProfileMatch[];
  busy: boolean;
  blockedReason: string | null;
  error: string | null;
  onUse: (match: SourceProfileMatch) => void;
  onReview: () => void;
}) {
  const [only] = matches.length === 1 ? matches : [];
  const [picked, setPicked] = useState<SourceProfileMatch | null>(only ?? null);
  const exact = matches[0]?.kind === 'exact';
  const heading = exact ? 'Matching profile' : 'Partly matching profile';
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
      <ReasonedButton
        label={exact ? (busy ? 'Uploading…' : 'Upload') : 'Review new columns'}
        busy={busy}
        reason={blockedReason ?? (picked === null ? 'Choose a profile.' : null)}
        onClick={() => picked && onUse(picked)}
      />
      <CommandError error={error} />
      <div className="text-center">
        <Button type="button" variant="outline" disabled={busy} onClick={onReview}>
          New profile
        </Button>
      </div>
    </section>
  );
}
