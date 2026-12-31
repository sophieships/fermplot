import { IconUserPlus } from '@tabler/icons-react';
import { useState } from 'react';
import { EmptyState } from '@/components/empty-state';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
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
import type { AccessRequest, AccessRequestStatus } from '@/lib/api/endpoints/access-requests';
import { formatTimestamp } from '@/lib/format-timestamp';
import type { ApproveAccessRequestBody } from '@/lib/validation/access-request.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { ApproveDialog } from './components/approve-dialog';
import { InviteLinkDialog, type IssuedInvite } from './components/invite-link-dialog';
import {
  useAccessRequestMutations,
  useAccessRequests,
  useApproveAccessRequest,
} from './hooks/use-access-requests';

const STATUS_TABS: { value: AccessRequestStatus; label: string }[] = [
  { value: 'pending', label: 'Pending' },
  { value: 'approved', label: 'Approved' },
  { value: 'declined', label: 'Declined' },
];

function StatusBadge({ status }: { status: AccessRequestStatus }): React.ReactElement {
  switch (status) {
    case 'approved':
      return <Badge labelCase="capitalize">{status}</Badge>;
    case 'declined':
      return (
        <Badge variant="outline" labelCase="capitalize">
          {status}
        </Badge>
      );
    case 'pending':
      return (
        <Badge variant="secondary" labelCase="capitalize">
          {status}
        </Badge>
      );
    default:
      return <Badge variant="outline">Unknown status</Badge>;
  }
}

function AdminsOnly(): React.ReactElement {
  return (
    <div className="flex min-h-[50vh] items-center justify-center px-6">
      <div className="max-w-md text-center">
        <p className="text-base font-medium">Platform administrators only</p>
      </div>
    </div>
  );
}

export default function AccessRequestsView(): React.ReactElement {
  const { principal, isLoading } = useCurrentUser();
  const isPlatformAdmin = principal?.platform_roles.includes('admin') ?? false;

  const [status, setStatus] = useState<AccessRequestStatus>('pending');
  const [approving, setApproving] = useState<AccessRequest | null>(null);
  const [approveOpen, setApproveOpen] = useState(false);
  const [declining, setDeclining] = useState<AccessRequest | null>(null);
  const [issuedInvite, setIssuedInvite] = useState<IssuedInvite | null>(null);

  const query = useAccessRequests(status, { enabled: isPlatformAdmin });
  const { decline, resendInvite } = useAccessRequestMutations();
  const approval = useApproveAccessRequest();

  if (isLoading) return <PageContainer />;
  if (!isPlatformAdmin) return <AdminsOnly />;

  // Reopening the same request keeps an uncertain attempt's key, so approving again replays it.
  const startApproval = (request: AccessRequest) => {
    if (approval.conflict || request.id !== approving?.id) approval.reset();
    setApproving(request);
    setApproveOpen(true);
  };

  const handleApprove = async (body: ApproveAccessRequestBody) => {
    if (!approving) return;
    const result = await approval.approve(approving.id, body);
    if (!result) return;
    setApproveOpen(false);
    setIssuedInvite({
      email: result.request.email,
      inviteUrl: result.invite_url,
      expiresAt: result.invite_expires_at,
    });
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
      <PageHeader title="Access requests" />

      {approval.conflict && (
        <p role="alert" className="text-destructive text-sm">
          {approval.error}
        </p>
      )}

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
        <LoadError error={query.error} onRetry={() => void query.refetch()} />
      ) : query.isPending ? (
        <p className="text-muted-foreground text-sm">Loading…</p>
      ) : requests.length === 0 ? (
        <EmptyState
          icon={IconUserPlus}
          title={`No ${status} requests`}
          description="Requests to join the lab appear here."
          action={
            <Button
              variant="outline"
              disabled={query.isFetching}
              onClick={() => void query.refetch()}
            >
              Refresh requests
            </Button>
          }
        />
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
                    {formatTimestamp(request.created_at, request.created_at ?? '—')}
                  </TableCell>
                  <TableCell>
                    <StatusBadge status={request.status} />
                  </TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      {request.status === 'pending' && (
                        <>
                          <Button size="sm" onClick={() => startApproval(request)}>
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

      {/* key: remounts the dialog per request so its form state resets. */}
      <ApproveDialog
        key={approving?.id ?? 'closed'}
        request={approveOpen && !approval.conflict ? approving : null}
        submitting={approval.busy}
        error={approval.error}
        onCancel={() => setApproveOpen(false)}
        onApprove={(body) => void handleApprove(body)}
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
