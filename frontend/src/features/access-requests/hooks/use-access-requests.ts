import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { commandSignature } from '@/hooks/use-command-replay';
import { accessRequestKeys } from '@/hooks/use-pending-access-request-count';
import { type CommandRefusal, useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type AccessRequestStatus,
  type ApproveAccessRequestResponse,
  accessRequestsAPI,
} from '@/lib/api/endpoints/access-requests';
import { usersAPI } from '@/lib/api/endpoints/users';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { oidcMode } from '@/lib/auth-mode';
import { toast } from '@/lib/toast';
import type { ApproveAccessRequestBody } from '@/lib/validation/access-request.schema';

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
      case 'idempotency_key_mismatch':
        return 'That request was already approved with other options. Refreshing the list.';
      case 'platform_admin_required':
        return 'Platform administrators only.';
      case 'user_has_password':
        if (oidcMode() === 'admin_password_only')
          return 'That account already has a sign-in method. Ask the owner to sign in.';
        return 'That account already has a password. Ask them to reset it from the sign-in page.';
      case null:
        break;
    }
    if (error.status === 403) return 'Platform administrators only.';
  }
  return `Could not ${action}. Try again.`;
}

function approveRefusal(failure: unknown): CommandRefusal | null {
  if (isUnsentRequest(failure)) return { error: errorMessage(failure, 'approve the request') };
  if (!isAPIError(failure) || failure.status >= 500) return null;
  const decided =
    (failure.status === 409 && problemCode(failure.body) !== 'command_busy') ||
    failure.status === 404;
  return { error: errorMessage(failure, 'approve the request'), conflict: decided };
}

export function useAccessRequests(status: AccessRequestStatus, { enabled = true } = {}) {
  return useQuery({
    queryKey: accessRequestKeys.list(status),
    queryFn: () => accessRequestsAPI.list(status),
    // Off for non-admins: the request would only 403.
    enabled,
  });
}

export function useAccessRequestMutations() {
  const queryClient = useQueryClient();
  // Every outcome, including a 409 for a request someone else decided, means the list is stale.
  const invalidate = () => queryClient.invalidateQueries({ queryKey: accessRequestKeys.all() });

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

  return { decline, resendInvite };
}

/** Approves one request at a time; a 409 or 404 refusal sets `conflict` and refreshes the list. */
export function useApproveAccessRequest() {
  const { run, ...command } = useReceiptCommand<ApproveAccessRequestResponse>({
    invalidate: [accessRequestKeys.all()],
    refusal: approveRefusal,
  });
  return {
    ...command,
    approve: (requestId: string, body: ApproveAccessRequestBody) =>
      run(commandSignature('access_request.approve', [requestId, body]), (key) =>
        accessRequestsAPI.approve(requestId, body, key)
      ),
  };
}
