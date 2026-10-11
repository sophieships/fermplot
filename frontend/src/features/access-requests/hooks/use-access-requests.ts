import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { accessRequestsAPI } from '@/lib/api/endpoints/access-requests';
import { usersAPI } from '@/lib/api/endpoints/users';
import { isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { ACCESS_REQUESTS_KEY } from '@/hooks/use-pending-access-request-count';
import type {
  AccessRequestStatus,
  ApproveAccessRequestBody,
} from '@/lib/validation/access-request.schema';

function errorMessage(error: unknown, action: string): string {
  if (isAPIError(error)) {
    const code = problemCode(error.body);
    switch (code) {
      case 'access_request_not_pending':
        return 'That request was already decided. Refreshing the list.';
      case 'access_request_not_found':
        return 'That request no longer exists. Refreshing the list.';
      case 'email_already_exists':
        return 'An account with that email already exists.';
      case 'platform_admin_required':
        return 'Platform administrators only.';
    }
    if (error.status === 403) return 'Platform administrators only.';
  }
  return `Could not ${action}. Try again.`;
}

export function useAccessRequests(status: AccessRequestStatus, { enabled = true } = {}) {
  return useQuery({
    queryKey: [...ACCESS_REQUESTS_KEY, status],
    queryFn: () => accessRequestsAPI.list(status),
    // Off for non-admins: the request would only 403.
    enabled,
  });
}

export function useAccessRequestMutations() {
  const queryClient = useQueryClient();
  // Every outcome, including a 409 for a request someone else decided, means the list is stale.
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ACCESS_REQUESTS_KEY });

  const approve = useMutation({
    mutationFn: ({ requestId, body }: { requestId: string; body: ApproveAccessRequestBody }) =>
      accessRequestsAPI.approve(requestId, body),
    onSuccess: invalidate,
    onError: (error: unknown) => {
      toast.error(errorMessage(error, 'approve the request'));
      void invalidate();
    },
  });

  const decline = useMutation({
    mutationFn: (requestId: string) => accessRequestsAPI.decline(requestId),
    onSuccess: () => {
      toast.success('Request declined');
      void invalidate();
    },
    onError: (error: unknown) => {
      toast.error(errorMessage(error, 'decline the request'));
      void invalidate();
    },
  });

  const resendInvite = useMutation({
    mutationFn: (userId: string) => usersAPI.invite(userId),
    onError: (error: unknown) => toast.error(errorMessage(error, 'issue a new invite')),
  });

  return { approve, decline, resendInvite };
}
