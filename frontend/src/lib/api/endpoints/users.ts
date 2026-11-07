import { type InviteLink, InviteLinkSchema } from '@/lib/validation/access-request.schema';
import {
  type DelegatedCredentialSummary,
  DelegatedCredentialSummarySchema,
} from '@/lib/validation/delegated-credentials.schema';
import { apiClient } from '../client';

export const usersAPI = {
  invite: (userId: string) =>
    apiClient.post<InviteLink>(`/users/${encodeURIComponent(userId)}/invite`, undefined, {
      workspaceId: null,
      schema: InviteLinkSchema,
    }),
  revokeApiToken: (userId: string, credentialId: string) =>
    apiClient.post<DelegatedCredentialSummary>(
      `/users/${encodeURIComponent(userId)}/api-tokens/${encodeURIComponent(credentialId)}/revoke`,
      undefined,
      { workspaceId: null, cache: 'no-store', schema: DelegatedCredentialSummarySchema }
    ),
};
