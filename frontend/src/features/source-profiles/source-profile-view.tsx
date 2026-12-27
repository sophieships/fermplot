import { Link } from '@tanstack/react-router';
import { Suspense } from 'react';
import { usePublishBreadcrumbTitle } from '@/components/breadcrumb-title-provider';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { CommandError, LazyRevisionReview } from '@/features/upload';
import { useRevisionConfirmation } from '@/hooks/use-revision-confirmation';
import { useSourceProfileRevision } from '@/hooks/use-source-profile-revision';
import { type SourceProfile, sourceProfileEtag } from '@/lib/api/endpoints/source-profiles';
import { batchLink } from '@/lib/batch-link';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import { profileRepairLink } from '@/lib/profile-repair-link';
import { humanizeCode } from '@/lib/status';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { useRetireProfile, useSourceProfile } from './hooks/use-source-profiles';

export { SourceProfileRepairView } from './source-profile-repair-view';

function PendingReview({ profile, revisionId }: { profile: SourceProfile; revisionId: string }) {
  const entry = profile.revisions.find((row) => row.id === revisionId);
  const approved = profile.revisions.find(
    (row) => row.state === 'approved' && entry && row.revision_number < entry.revision_number
  );
  const current = useSourceProfileRevision(profile.id, revisionId);
  const previous = useSourceProfileRevision(profile.id, approved?.id);
  if (!entry) return <CommandError error="Revision unavailable. Check profile history." />;
  if (entry.state !== 'proposed')
    return (
      <Alert>
        <AlertDescription>
          Revision {entry.revision_number} {entry.state} by {entry.decided_by}.
        </AlertDescription>
      </Alert>
    );
  const failed = [current, previous].find((query) => query.isError);
  if (failed) return <LoadError error={failed.error} onRetry={() => void failed.refetch()} />;
  if (!current.data || (approved && !previous.data)) return <Skeleton className="h-40" />;
  if (
    current.data.id !== revisionId ||
    current.data.profile_id !== profile.id ||
    current.data.state !== 'proposed'
  ) {
    return <CommandError error="Reload profile history to check the revision." />;
  }
  return (
    <LazyRevisionReview
      revision={current.data}
      previous={previous.data}
      superseded={profile.revisions.some(
        (row) => row.state === 'approved' && row.revision_number > entry.revision_number
      )}
    />
  );
}

function rulesStale(revision: SourceProfile['revisions'][number]): boolean {
  return revision.state === 'approved' && revision.stale_rules.length > 0;
}

function revisionStateLabel(state: SourceProfile['revisions'][number]['state']): string {
  switch (state) {
    case 'proposed':
    case 'approved':
    case 'rejected':
      return humanizeCode(state);
    default:
      return 'Unknown revision state';
  }
}

function Moment({ by, at }: { by: string | null; at: string | null }) {
  return (
    by &&
    at && (
      <>
        {by}
        <span className="text-muted-foreground block text-xs" title={timestampTitle(at)}>
          {formatTimestamp(at)}
        </span>
      </>
    )
  );
}

function Retire({ profile }: { profile: SourceProfile }) {
  const command = useRetireProfile(profile.id);
  const confirmation = useRevisionConfirmation(command.busy ? null : sourceProfileEtag(profile));
  return (
    <div className="flex flex-col items-end gap-2">
      <AlertDialog {...confirmation}>
        <AlertDialogTrigger asChild>
          <Button variant="outline" disabled={command.busy}>
            {command.busy ? 'Retiring…' : 'Retire'}
          </Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Retire {profile.name}?</AlertDialogTitle>
            <AlertDialogDescription>
              A retired profile takes no new revision, approval or upload. This cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                if (confirmation.open) void command.retire();
              }}
            >
              Retire profile
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {command.error && (
        <Alert variant="error">
          <AlertDescription>{command.error}</AlertDescription>
        </Alert>
      )}
    </div>
  );
}

export default function SourceProfileView({
  profileId,
  revisionId,
}: {
  profileId: string;
  revisionId?: string;
}) {
  const { principal, scopeKey } = useCurrentUser();
  const query = useSourceProfile(profileId);
  usePublishBreadcrumbTitle(query.data?.name);

  if (query.isPending) return <Skeleton className="m-6 h-40" />;
  const loadError = query.isError && (
    <LoadError error={query.error} onRetry={() => void query.refetch()} />
  );
  if (!query.data) return <PageContainer>{loadError}</PageContainer>;
  const profile = query.data;
  const canWrite =
    profile.retired_at === null &&
    permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  return (
    <PageContainer>
      <div className="flex flex-col gap-4">
        <PageHeader
          title={profile.name}
          titleAside={profile.retired_at && <Badge variant="outline">Retired</Badge>}
          actions={canWrite && <Retire profile={profile} />}
        />
        {loadError}
        {revisionId && canWrite && !loadError && (
          <Suspense fallback={<Skeleton className="h-40" />}>
            <PendingReview
              key={`${scopeKey}:${revisionId}`}
              profile={profile}
              revisionId={revisionId}
            />
          </Suspense>
        )}
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead scope="col">Revision</TableHead>
              <TableHead scope="col">State</TableHead>
              <TableHead scope="col" className="text-right">
                Sources
              </TableHead>
              <TableHead scope="col">Proposed</TableHead>
              <TableHead scope="col">Decided</TableHead>
              {canWrite && (
                <TableHead scope="col" className="sr-only">
                  Actions
                </TableHead>
              )}
            </TableRow>
          </TableHeader>
          <TableBody>
            {profile.revisions.map((revision) => (
              <TableRow key={revision.id}>
                <TableCell className="font-mono tabular-nums">{revision.revision_number}</TableCell>
                <TableCell>
                  <div className="flex flex-wrap items-center gap-2">
                    {revisionStateLabel(revision.state)}
                    {rulesStale(revision) && (
                      <Badge variant="status" tone="caution">
                        Rules out of date
                      </Badge>
                    )}
                  </div>
                </TableCell>
                <TableCell className="text-right font-mono tabular-nums">
                  {revision.source_count}
                </TableCell>
                <TableCell>
                  <Moment by={revision.proposed_by} at={revision.proposed_at} />
                </TableCell>
                <TableCell>
                  <Moment by={revision.decided_by} at={revision.decided_at} />
                </TableCell>
                {canWrite && (
                  <TableCell className="space-x-2 text-right">
                    {revision.state === 'proposed' && (
                      <Button asChild variant="outline" size="sm">
                        <Link
                          to="/data-library/source-profiles/$id"
                          params={{ id: profile.id }}
                          search={{ revision: revision.id }}
                        >
                          Review
                        </Link>
                      </Button>
                    )}
                    {rulesStale(revision) &&
                      (revision.id === profile.latest_approved_revision_id ||
                        revision.pinned_source_count > 0) && (
                        <Button asChild variant="outline" size="sm">
                          <Link {...profileRepairLink(profile.id, revision.id)}>Review again</Link>
                        </Button>
                      )}
                    {revision.state === 'approved' && (
                      <Button asChild variant="outline" size="sm">
                        <Link {...batchLink(profile.id, revision.id)}>Batch ingest</Link>
                      </Button>
                    )}
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </PageContainer>
  );
}
