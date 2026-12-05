'use client';

import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import type { ChannelCandidates } from '@/lib/api/endpoints/source-files';
import type { FileKind } from '@/lib/api/endpoints/upload';
import { fileKindOf, type ProfileApproval } from '../hooks/use-profile-approval';
import { useRulePreview } from '../hooks/use-rule-preview';
import type { Extension } from '../lib/profile-matches';
import { boundRefusal, CommandError, previewReason, ReasonedButton } from './layout-review-approve';
import { LayoutRefusalAlert, LayoutReviewPreview } from './layout-review-preview';
import { ruleControls } from './layout-review-rules';

/**
 * A partly matching profile's next revision, reviewed on the file's new headers and on any
 * known header whose rule conflicts with its unit or setpoint label. Other known headers
 * keep their layout and channel rules.
 */
export function LayoutReviewExtend({
  stagedId,
  extension: { match, next },
  timezone,
  channels,
  busy,
  blockedReason,
  approval,
  onUpload,
  onReview,
}: {
  stagedId: string;
  extension: Extension;
  timezone: string;
  channels: readonly ChannelCandidates[];
  busy: boolean;
  blockedReason: string | null;
  approval: ProfileApproval;
  onUpload: (revisionId: string, fileKind: FileKind) => void;
  onReview: () => void;
}) {
  const zone = timezone || null;
  const isNew = (channel: string) => match.new.includes(channel);
  const rules = useRulePreview(stagedId, next.layout, zone, {
    kept: next.channels,
    editable: isNew,
  });
  const { preview } = rules;
  const current = preview.data && !preview.isPlaceholderData ? preview.data : null;
  const working = busy || approval.busy;
  const bound = preview.isError ? boundRefusal(preview.error) : null;

  async function approve() {
    if (!current) return;
    const revisionId = await approval.approve(
      { profileId: match.profile.id },
      { layout: current.profile, channels: current.channels, timezone: zone },
      current.preview.preview_digest
    );
    if (revisionId) onUpload(revisionId, fileKindOf(current.profile));
  }

  return (
    <section aria-labelledby="layout-extend-heading" className="mt-6 space-y-5">
      <h3 id="layout-extend-heading" className="text-lg font-medium">
        New columns for {match.profile.name}
      </h3>
      {preview.data && (
        <LayoutReviewPreview
          preview={preview.data.preview}
          zone={timezone}
          stale={current === null || preview.isFetching}
          rule={ruleControls(rules, channels, working)}
          shows={(series) => rules.choices.has(series.channel)}
        />
      )}
      {bound ? (
        <LayoutRefusalAlert title="Too large to preview" refusal={bound} />
      ) : preview.isError ? (
        <LoadError error={preview.error} onRetry={() => void preview.refetch()} />
      ) : null}
      <ReasonedButton
        label={working ? 'Approving…' : 'Approve'}
        busy={working}
        reason={blockedReason ?? previewReason(rules)}
        onClick={() => void approve()}
      />
      <CommandError error={approval.error} />
      <div className="text-center">
        <Button type="button" variant="outline" disabled={working} onClick={onReview}>
          New profile
        </Button>
      </div>
    </section>
  );
}
