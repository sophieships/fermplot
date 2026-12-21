import type { ReactNode } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import type { ChannelCandidates } from '@/lib/api/endpoints/source-files';
import type { FileKind } from '@/lib/api/endpoints/upload';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import type { ChannelRules } from '@/lib/validation/source-profiles.schema';
import { fileKindOf, type ProfileApproval } from '../hooks/use-profile-approval';
import { useRulePreview } from '../hooks/use-rule-preview';
import { boundRefusal, CommandError, previewReason, ReasonedButton } from './layout-review-approve';
import { LayoutRefusalAlert, LayoutReviewPreview } from './layout-review-preview';
import { ruleControls } from './layout-review-rules';

/**
 * Reviews selected channels in the next revision of an existing profile.
 */
export function LayoutReviewExtend({
  stagedId,
  profile,
  layout,
  kept,
  editable,
  children,
  repair,
  timezone,
  channels,
  busy,
  blockedReason,
  approval,
  onApproved,
  onReview,
}: {
  stagedId: string;
  profile: { id: string; name: string };
  layout: LayoutFields | null;
  kept: ChannelRules;
  editable: readonly string[];
  children?: ReactNode;
  repair?: boolean;
  timezone: string;
  channels: readonly ChannelCandidates[];
  busy: boolean;
  blockedReason: string | null;
  approval: ProfileApproval;
  onApproved: (revisionId: string, fileKind: FileKind) => void;
  onReview?: () => void;
}) {
  const zone = timezone || null;
  const rules = useRulePreview(stagedId, layout, zone, {
    kept,
    editable: (channel) => editable.includes(channel),
    repair,
  });
  const { preview } = rules;
  const current = preview.data && !preview.isPlaceholderData ? preview.data : null;
  const working = busy || approval.busy;
  const bound = preview.isError ? boundRefusal(preview.error) : null;
  const displayed = preview.data?.preview ?? (repair ? rules.listing?.preview : undefined);
  const missing =
    repair && rules.listing && editable.find((channel) => !rules.choices.has(channel));

  async function approve() {
    if (!current) return;
    const revisionId = await approval.approve(
      { profileId: profile.id },
      { layout: current.profile, channels: current.channels, timezone: zone },
      current.preview.preview_digest
    );
    if (revisionId) onApproved(revisionId, fileKindOf(current.profile));
  }

  return (
    <section
      aria-label={repair ? 'Channel rules' : undefined}
      aria-labelledby={repair ? undefined : 'layout-extend-heading'}
      className="mt-6 space-y-5"
    >
      {!repair && (
        <h3 id="layout-extend-heading" className="text-lg font-medium">
          {editable.length ? 'New columns' : 'Review layout'} for {profile.name}
        </h3>
      )}
      {children}
      {layout && displayed && (
        <LayoutReviewPreview
          preview={displayed}
          zone={timezone}
          stale={current === null || preview.isFetching}
          rule={rules.choices.size ? ruleControls(rules, channels, working) : undefined}
          shows={rules.choices.size ? (series) => rules.choices.has(series.channel) : undefined}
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
        reason={
          blockedReason ??
          (missing ? `Choose an example file with “${missing}”.` : previewReason(rules))
        }
        onClick={() => void approve()}
      />
      <CommandError error={approval.error} />
      {onReview && (
        <div className="text-center">
          <Button type="button" variant="outline" disabled={working} onClick={onReview}>
            New profile
          </Button>
        </div>
      )}
    </section>
  );
}
