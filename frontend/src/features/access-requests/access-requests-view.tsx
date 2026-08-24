'use client';

import { IconUserPlus } from '@tabler/icons-react';
import { useState } from 'react';
import { PageContainer } from '@/components/page-container';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import type {
  AccessRequest,
  AccessRequestStatus,
  ApproveAccessRequestBody,
} from '@/lib/validation/access-request.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { ApproveDialog } from './components/approve-dialog';
import { InviteLinkDialog, type IssuedInvite } from './components/invite-link-dialog';
import { useAccessRequestMutations, useAccessRequests } from './hooks/use-access-requests';

const STATUS_TABS: { value: AccessRequestStatus; label: string }[] = [
  { value: 'pending', label: 'Pending' },
  { value: 'approved', label: 'Approved' },
  { value: 'declined', label: 'Declined' },
];

function formatWhen(iso: string | null): string {
  if (!iso) return '—';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

function StatusBadge({ status }: { status: AccessRequestStatus }): React.ReactElement {
  const variant =
    status === 'approved' ? 'default' : status === 'declined' ? 'outline' : 'secondary';
  return (
    <Badge variant={variant} className="capitalize">
      {status}
    </Badge>
  );
}

function AdminsOnly(): React.ReactElement {
  return (
    <div className="flex min-h-[50vh] items-center justify-center px-6">
      <div className="max-w-md text-center">
        <p className="text-base font-medium">Platform administrators only</p>
        <p className="text-muted-foreground mt-2 text-sm">
          Access requests are reviewed by the people who run this fermPlot deployment.
        </p>
      </div>
    </div>
  );
}

export default function AccessRequestsView(): React.ReactElement {
  const { principal, isLoading } = useCurrentUser();
  const isPlatformAdmin = principal?.platform_roles.includes('admin') ?? false;

  const [status, setStatus] = useState<AccessRequestStatus>('pending');
  const [approving, setApproving] = useState<AccessRequest | null>(null);
  const [declining, setDeclining] = useState<AccessRequest | null>(null);
  const [issuedInvite, setIssuedInvite] = useState<IssuedInvite | null>(null);

  const query = useAccessRequests(status, { enabled: isPlatformAdmin });
  const { approve, decline, resendInvite } = useAccessRequestMutations();

  if (isLoading) return <PageContainer />;
  if (!isPlatformAdmin) return <AdminsOnly />;

  const handleApprove = (body: ApproveAccessRequestBody) => {
    if (!approving) return;
    const request = approving;
    approve.mutate(
      { requestId: request.id, body },
      {
        onSuccess: (result) => {
          setApproving(null);
          setIssuedInvite({
            email: result.request.email,
            inviteUrl: result.invite_url,
            expiresAt: result.invite_expires_at,
          });
        },
      }
    );
  };

  const handleDecline = () => {
    if (!declining) return;
    decline.mutate(declining.id, { onSettled: () => setDeclining(null) });
  };

  const handleResend = (request: AccessRequest) => {
    if (!request.user_id) return;
    resendInvite.mutate(request.user_id, {
      onSuccess: (result) =>
        setIssuedInvite({
          email: request.email,
          inviteUrl: result.invite_url,
          expiresAt: result.invite_expires_at,
        }),
    });
  };

  const requests = query.data?.requests ?? [];

  return (
    <PageContainer className="flex flex-col gap-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold">
            <IconUserPlus className="size-6" />
            Access Requests
          </h1>
          <p className="text-muted-foreground mt-1 text-sm">
            People who asked for a fermPlot account. Approving one creates the account, a workspace
            they administer, and an invite link to set their password.
          </p>
        </div>
      </div>

      <Tabs value={status} onValueChange={(value) => setStatus(value as AccessRequestStatus)}>
        <TabsList>
          {STATUS_TABS.map((tab) => (
            <TabsTrigger key={tab.value} value={tab.value}>
              {tab.label}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>

      {query.isError ? (
        <div className="text-destructive flex items-center gap-3 text-sm">
          Could not load access requests.
          <Button size="sm" variant="outline" onClick={() => void query.refetch()}>
            Retry
          </Button>
        </div>
      ) : query.isPending ? (
        <p className="text-muted-foreground text-sm">Loading…</p>
      ) : requests.length === 0 ? (
        <p className="text-muted-foreground text-sm">No {status} requests.</p>
      ) : (
        <div className="overflow-x-auto rounded-md border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Email</TableHead>
                <TableHead>Organization</TableHead>
                <TableHead>Reason</TableHead>
                <TableHead>Requested</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {requests.map((request) => (
                <TableRow key={request.id}>
                  <TableCell className="font-medium">{request.display_name}</TableCell>
                  <TableCell>{request.email}</TableCell>
                  <TableCell>{request.organization ?? '—'}</TableCell>
                  <TableCell className="max-w-xs whitespace-pre-wrap">
                    {request.reason ?? '—'}
                  </TableCell>
                  <TableCell className="whitespace-nowrap">
                    {formatWhen(request.created_at)}
                  </TableCell>
                  <TableCell>
                    <StatusBadge status={request.status} />
                  </TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      {request.status === 'pending' && (
                        <>
                          <Button size="sm" onClick={() => setApproving(request)}>
                            Approve
                          </Button>
                          <Button size="sm" variant="outline" onClick={() => setDeclining(request)}>
                            Decline
                          </Button>
                        </>
                      )}
                      {request.status === 'approved' && request.user_id && (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={resendInvite.isPending}
                          onClick={() => handleResend(request)}
                        >
                          Resend invite
                        </Button>
                      )}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      {/* Keyed on the request so every open starts from that request's defaults. */}
      <ApproveDialog
        key={approving?.id ?? 'closed'}
        request={approving}
        submitting={approve.isPending}
        onCancel={() => setApproving(null)}
        onApprove={handleApprove}
      />

      <Dialog
        open={declining !== null}
        onOpenChange={(open) => {
          if (!open && !decline.isPending) setDeclining(null);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Decline {declining?.display_name}?</DialogTitle>
            <DialogDescription>
              {declining?.email} will not be notified and can apply again later.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setDeclining(null)}
              disabled={decline.isPending}
            >
              Cancel
            </Button>
            <Button variant="destructive" onClick={handleDecline} disabled={decline.isPending}>
              {decline.isPending ? 'Declining…' : 'Decline'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <InviteLinkDialog invite={issuedInvite} onClose={() => setIssuedInvite(null)} />
    </PageContainer>
  );
}
