'use client';

import { useQuery } from '@tanstack/react-query';
import { lazy, Suspense, useState } from 'react';
import { usePublishBreadcrumbTitle } from '@/components/breadcrumb-title-provider';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import { permitsWorkspaceWrite } from '@/features/runs';
import {
  CommandError,
  fileIdentity,
  LazyLayoutReviewExtend,
  plainUploadRefusal,
  useProfileApproval,
} from '@/features/upload';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type StagedSourceFileReceipt, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import {
  type SourceProfile,
  type SourceProfileRevision,
  sourceProfilesAPI,
} from '@/lib/api/endpoints/source-profiles';
import { retryUnlessRefused } from '@/lib/query-client';
import type { ChannelRules } from '@/lib/validation/source-profiles.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useSourceProfile, useSourceProfileRevision } from './hooks/use-source-profiles';

const RepairSources = lazy(() => import('./repair-sources'));

function RepairReview({
  profile,
  revision,
  onApproved,
}: {
  profile: SourceProfile;
  revision: SourceProfileRevision;
  onApproved: (id: string) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const stage = useReceiptCommand<StagedSourceFileReceipt>({
    invalidate: [],
    refusal: plainUploadRefusal,
  });
  const stagedId = stage.receipt?.result.id ?? null;
  const approval = useProfileApproval(stagedId);
  const editable = revision.stale_rules.map(({ channel }) => channel);
  const kept: ChannelRules = Object.fromEntries(
    Object.entries(revision.channels).map(([channel, rule]) => [
      channel,
      rule.action === 'metric' && editable.includes(channel)
        ? { action: 'metric', metric_id: rule.metric_id, unit_id: rule.unit_id }
        : rule,
    ])
  );

  const stageFile = (example: File) =>
    stage.run(commandSignature('source_files.stage', fileIdentity(example)), (key) =>
      sourceFilesAPI.stage(example, key)
    );

  return (
    <>
      <div className="w-full max-w-md space-y-2">
        <Label htmlFor="repair-example">Example file</Label>
        <Input
          id="repair-example"
          type="file"
          disabled={stage.busy || approval.busy}
          onChange={(event) => {
            const example = event.target.files?.[0];
            if (!example) return;
            setFile(example);
            void stageFile(example);
          }}
        />
        {stage.busy && (
          <p role="status" className="text-sm text-muted-foreground">
            Staging…
          </p>
        )}
        <CommandError error={stage.error} />
        {stage.error && file && (
          <Button variant="outline" onClick={() => void stageFile(file)}>
            Stage again
          </Button>
        )}
      </div>
      {stagedId && (
        <Suspense fallback={<Skeleton className="h-40" />}>
          <LazyLayoutReviewExtend
            key={stagedId}
            stagedId={stagedId}
            profile={profile}
            layout={revision.layout}
            kept={kept}
            editable={editable}
            repair
            timezone={revision.example_timezone ?? ''}
            channels={[]}
            busy={stage.busy}
            blockedReason={null}
            approval={approval}
            onApproved={onApproved}
          />
        </Suspense>
      )}
    </>
  );
}

export function SourceProfileRepairView({
  profileId,
  revisionId,
}: {
  profileId: string;
  revisionId: string;
}) {
  const { principal, scopeKey } = useCurrentUser();
  const [approved, setApproved] = useState<string | null>();
  const profile = useSourceProfile(profileId);
  const revision = useSourceProfileRevision(profileId, revisionId);
  usePublishBreadcrumbTitle(profile.data?.name);
  const number = revision.data?.revision_number;
  const canWrite = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const denied = !canWrite
    ? 'Reviewing rules requires the technician role.'
    : profile.data?.retired_at
      ? 'This profile is retired.'
      : null;
  const stale = revision.data?.state === 'approved' && revision.data.stale_rules.length > 0;
  const eligible =
    profile.data?.latest_approved_revision_id === revisionId ||
    (revision.data?.pinned_source_count ?? 0) > 0;
  const candidates = profile.data?.revisions
    .filter((row) => row.revision_number > (number ?? Infinity))
    .filter((row) => row.state === 'approved' && row.stale_rules.length === 0)
    .map((row) => row.id);
  const resuming =
    approved === undefined && !denied && stale && eligible && Boolean(candidates?.length);
  const reusable = useQuery({
    queryKey: ['repair-revision', scopeKey, profileId, revisionId, candidates],
    enabled: resuming,
    retry: retryUnlessRefused,
    queryFn: async ({ signal }) => {
      const layout = JSON.stringify(revision.data?.layout);
      for (const id of candidates ?? []) {
        const next = await sourceProfilesAPI.revision(profileId, id, { signal });
        if (!next.stale_rules.length && JSON.stringify(next.layout) === layout) return id;
      }
      return null;
    },
  });
  const target = resuming ? reusable.data : approved;
  const failed = [profile, revision, ...(resuming ? [reusable] : [])].find(
    (query) => query.isError
  );
  return (
    <PageContainer>
      <div className="flex flex-col gap-6">
        <PageHeader title={number ? `Review rules, revision ${number}` : 'Review rules'} />
        {failed ? (
          <LoadError error={failed.error} onRetry={() => void failed.refetch()} />
        ) : !profile.data || !revision.data || (resuming && reusable.isPending) ? (
          <Skeleton className="h-40" />
        ) : !denied && target ? (
          <RepairSources
            key={target}
            profileId={profileId}
            staleRevisionId={revisionId}
            approvedRevisionId={target}
            onReview={resuming ? () => setApproved(null) : undefined}
          />
        ) : !denied && stale && eligible ? (
          <RepairReview profile={profile.data} revision={revision.data} onApproved={setApproved} />
        ) : (
          <CommandError
            error={
              denied ??
              (stale
                ? 'This revision has no pinned sources.'
                : 'This revision has no rules to review.')
            }
          />
        )}
      </div>
    </PageContainer>
  );
}
