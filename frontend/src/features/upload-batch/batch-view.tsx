'use client';

import { useQuery } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useState } from 'react';
import { usePublishBreadcrumbTitle } from '@/components/breadcrumb-title-provider';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Skeleton } from '@/components/ui/skeleton';
import { useSourceProfile } from '@/features/source-profiles/hooks/use-source-profiles';
import { CommandError } from '@/features/upload/components/layout-review-approve';
import { sourceProfilesAPI } from '@/lib/api/endpoints/source-profiles';
import { batchLink } from '@/lib/batch-link';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';
import { BatchOutcome } from './components/batch-outcome';
import { BatchTable } from './components/batch-table';

/** The batch screen of one approved revision: its staged files to plan, or a planned batch. */
export default function BatchView({
  profileId,
  revisionId,
  batchId,
}: {
  profileId: string;
  revisionId: string;
  batchId: string | null;
}) {
  const navigate = useNavigate();
  const { scopeKey } = useCurrentUser();
  const [planned, setPlanned] = useState<string | null>(null);
  const profile = useSourceProfile(profileId);
  const revision = useQuery({
    queryKey: ['source-profile-revision', scopeKey, profileId, revisionId],
    queryFn: ({ signal }) => sourceProfilesAPI.revision(profileId, revisionId, { signal }),
    retry: retryUnlessRefused,
  });
  usePublishBreadcrumbTitle(profile.data?.name);
  const shown = batchId ?? planned;
  const failure = profile.error ?? revision.error;
  const state = revision.data?.state;
  const blocked =
    profile.data?.retired_at != null
      ? 'This profile is retired.'
      : state === undefined || state === 'approved'
        ? null
        : state === 'proposed' || state === 'rejected'
          ? 'Only an approved revision ingests a batch.'
          : 'Unknown revision state';
  const onPlanned = (id: string) => {
    setPlanned(id);
    void navigate({ ...batchLink(profileId, revisionId, id), replace: true });
  };
  let body: React.ReactNode;
  if (shown) body = <BatchOutcome batchId={shown} />;
  else if (failure) {
    body = (
      <LoadError
        error={failure}
        onRetry={() => {
          if (profile.isError) void profile.refetch();
          if (revision.isError) void revision.refetch();
        }}
      />
    );
  } else if (!profile.data || !revision.data) body = <Skeleton className="h-40" />;
  else if (blocked) body = <CommandError error={blocked} />;
  else body = <BatchTable profileId={profileId} revision={revision.data} onPlanned={onPlanned} />;
  const number = revision.data?.revision_number;
  return (
    <PageContainer>
      <div className="flex flex-col gap-6">
        <PageHeader title={number ? `Batch ingest, revision ${number}` : 'Batch ingest'} />
        {body}
      </div>
    </PageContainer>
  );
}
