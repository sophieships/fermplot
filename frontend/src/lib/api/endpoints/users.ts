import { openapiRequest } from '../openapi-client';

export const usersAPI = {
  invite: (userId: string) =>
    openapiRequest(
      'post',
      '/api/users/{user_id}/invite',
      { params: { path: { user_id: userId } } },
      { workspaceId: null }
    ),
  revokeApiToken: (userId: string, credentialId: string) =>
    openapiRequest(
      'post',
      '/api/users/{user_id}/api-tokens/{token_id}/revoke',
      { params: { path: { user_id: userId, token_id: credentialId } } },
      { workspaceId: null, cache: 'no-store' }
    ),
};
