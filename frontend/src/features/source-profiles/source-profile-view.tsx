'use client';

import Link from 'next/link';
import { usePublishBreadcrumbTitle } from '@/components/breadcrumb-title-provider';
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
import { permitsWorkspaceWrite } from '@/features/runs/lib/workspace-role';
import { batchHref } from '@/features/upload-batch/lib/batch-rows';
import type { SourceProfile } from '@/lib/api/endpoints/source-profiles';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import { humanizeCode } from '@/lib/status';
import { useCurrentUser } from '@/providers/auth-provider';
import { useRetireProfile, useSourceProfile } from './hooks/use-source-profiles';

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
  return (
    <div className="flex flex-col items-end gap-2">
      <AlertDialog>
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
            <AlertDialogAction onClick={() => void command.retire()}>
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

export default function SourceProfileView({ profileId }: { profileId: string }) {
  const { principal } = useCurrentUser();
  const query = useSourceProfile(profileId);
  usePublishBreadcrumbTitle(query.data?.name);

  if (query.isPending) return <Skeleton className="m-6 h-40" />;
  if (query.isError) {
    return (
      <PageContainer>
        <Alert variant="error">
          <AlertDescription>{getApiErrorMessage(query.error)}</AlertDescription>
        </Alert>
      </PageContainer>
    );
  }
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
                <TableCell>{revisionStateLabel(revision.state)}</TableCell>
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
                  <TableCell className="text-right">
                    {revision.state === 'approved' && (
                      <Button asChild variant="outline" size="sm">
                        <Link href={batchHref(profile.id, revision.id)}>Batch ingest</Link>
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
