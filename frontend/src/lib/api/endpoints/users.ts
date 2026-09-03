import { type InviteLink, InviteLinkSchema } from '@/lib/validation/access-request.schema';
import { apiClient } from '../client';

export const usersAPI = {
  invite: (userId: string) =>
    apiClient.post<InviteLink>(`/users/${encodeURIComponent(userId)}/invite`, undefined, {
      workspaceId: null,
      schema: InviteLinkSchema,
    }),
};
