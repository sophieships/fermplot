import { skipToken, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  parseProfileDocument,
  type SourceFileInspection,
  sourceFilesAPI,
} from '@/lib/api/endpoints/source-files';
import type { FileKind } from '@/lib/api/endpoints/upload';
import { useCurrentUser } from '@/providers/auth-provider';
import { fileKindOf, useProfileApproval } from '../hooks/use-profile-approval';
import { useRulePreview } from '../hooks/use-rule-preview';
import { CommandError, previewReason, ReasonedButton } from './layout-review-approve';
import { LayoutReviewPreview } from './layout-review-preview';
import { ruleControls } from './layout-review-rules';
import { SELECT_CLASS } from './upload-read-options';

type Candidate = NonNullable<SourceFileInspection['library']>[number];

interface ReviewProps {
  stagedId: string;
  timezone: string;
  busy: boolean;
  blockedReason: string | null;
  onUpload: (stagedId: string, revisionId: string, kind: FileKind) => void;
}

function Reading({
  item,
  stagedId,
  timezone,
  busy,
  blockedReason,
  onUpload,
}: ReviewProps & { item: Candidate }) {
  const { scopeKey } = useCurrentUser();
  const [name, setName] = useState(item.name);
  const [series, setSeries] = useState('');
  const approval = useProfileApproval(stagedId);
  const draft = item.draft && parseProfileDocument(item.draft);
  const listing = useQuery({
    queryKey: ['library-series', scopeKey, stagedId, item.id],
    queryFn:
      draft && item.choose_series
        ? ({ signal }) =>
            sourceFilesAPI.series(stagedId, { layout_profile: draft.layout }, { signal })
        : skipToken,
  });
  const layout = item.choose_series
    ? series && draft
      ? { ...draft.layout, series: { select: series } }
      : null
    : (draft?.layout ?? null);
  const rules = useRulePreview(stagedId, layout, timezone || null, {
    kept: draft?.channels,
    editable: (channel) => !Object.hasOwn(draft?.channels ?? {}, channel),
  });
  const { preview } = rules;
  const locked = approval.busy || busy;
  async function save() {
    if (!preview.data || !layout) return;
    const revision = await approval.approve(
      { name: name.trim() },
      { layout, channels: preview.data.channels, timezone: timezone || null },
      preview.data.preview.preview_digest
    );
    if (revision) onUpload(stagedId, revision, fileKindOf(layout));
  }
  return (
    <>
      {item.changes.length > 0 && <p className="text-sm">{item.changes.join(', ')}</p>}
      {!draft ? (
        <CommandError error="Review the columns to finish this layout." />
      ) : (
        <>
          {item.choose_series && (
            <label className="block text-sm">
              Series
              <select
                className={SELECT_CLASS}
                value={series}
                disabled={locked}
                onChange={(event) => setSeries(event.target.value)}
              >
                <option value="">Choose a series</option>
                {listing.data?.series.map(({ label, row_count }) => (
                  <option key={label} value={label}>
                    {label} ({row_count} rows)
                  </option>
                ))}
              </select>
            </label>
          )}
          {listing.error && (
            <LoadError error={listing.error} onRetry={() => void listing.refetch()} />
          )}
          <CommandError error={listing.data?.refusal?.message ?? null} />
          {preview.error && (
            <LoadError error={preview.error} onRetry={() => void preview.refetch()} />
          )}
          {layout && preview.data && (
            <LayoutReviewPreview
              zone={timezone}
              preview={preview.data.preview}
              stale={preview.isFetching || preview.isPlaceholderData}
              rule={ruleControls(rules, [], locked)}
            />
          )}
          <label className="block text-sm">
            Profile name
            <Input
              value={name}
              maxLength={255}
              disabled={locked || approval.profileCreated}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
          <ReasonedButton
            label="Approve"
            busy={locked}
            reason={
              blockedReason ??
              (!layout
                ? 'Choose a series.'
                : !name.trim()
                  ? 'Name the profile.'
                  : previewReason(rules))
            }
            onClick={() => void save()}
          />
          <CommandError error={approval.error} />
        </>
      )}
    </>
  );
}

export default function LibraryReview({
  items,
  onReview,
  ...props
}: ReviewProps & { items: Candidate[]; onReview: () => void }) {
  const exact = items.filter((item) => item.exact);
  const [id, setId] = useState(exact.length === 1 ? exact[0].id : '');
  const selected = items.find((item) => item.id === id);
  return (
    <section className="mt-5 space-y-4">
      <label className="block text-sm font-medium">
        Built-in layout
        <select
          className={SELECT_CLASS}
          value={id}
          onChange={(event) => setId(event.target.value)}
          disabled={props.busy}
        >
          <option value="">Choose a layout</option>
          {items.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name} ({item.exact ? 'exact match' : 'possible match'})
            </option>
          ))}
        </select>
      </label>
      {selected && <Reading key={id} item={selected} {...props} />}
      <Button variant="outline" disabled={props.busy} onClick={onReview}>
        Review columns manually
      </Button>
    </section>
  );
}
