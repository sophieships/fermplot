import { type InviteLink, InviteLinkSchema } from '@/lib/validation/access-request.schema';
import { apiClient } from '../client';

export const usersAPI = {
  /**
   * Mint and email a fresh invite / set-password link for an existing account.
   * Platform-admin only; the link in the response is for forwarding by hand
   * when mail does not arrive.
   */
  invite: (userId: string) =>
    apiClient.post<InviteLink>(`/users/${encodeURIComponent(userId)}/invite`, undefined, {
      workspaceId: null,
      schema: InviteLinkSchema,
    }),
};
