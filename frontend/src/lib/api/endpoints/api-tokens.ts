import {
  type DelegatedCredentialCreate,
  type DelegatedCredentialCreated,
  DelegatedCredentialCreatedSchema,
  type DelegatedCredentialList,
  DelegatedCredentialListSchema,
  type DelegatedCredentialSummary,
  DelegatedCredentialSummarySchema,
} from '@/lib/validation/delegated-credentials.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export const apiTokensAPI = {
  list: (config: RequestConfig = {}) =>
    apiClient.get<DelegatedCredentialList>('/api-tokens', {
      ...config,
      cache: 'no-store',
      schema: DelegatedCredentialListSchema,
    }),
  create: (body: DelegatedCredentialCreate, key: string, config: RequestConfig = {}) =>
    apiClient.post<DelegatedCredentialCreated>('/api-tokens', body, {
      ...config,
      cache: 'no-store',
      // Creation is the show-once exception to receipt replay: a retry of the same key
      // answers `secret_available: false`, so the client must never retry it silently.
      retry: { times: 1 },
      schema: DelegatedCredentialCreatedSchema,
      headers: { 'Idempotency-Key': key },
    }),
  revoke: (credentialId: string, config: RequestConfig = {}) =>
    apiClient.post<DelegatedCredentialSummary>(
      `/api-tokens/${encodeURIComponent(credentialId)}/revoke`,
      undefined,
      { ...config, cache: 'no-store', schema: DelegatedCredentialSummarySchema }
    ),
  revokeInWorkspace: (credentialId: string, config: RequestConfig = {}) =>
    apiClient.post<DelegatedCredentialSummary>(
      `/workspace-api-tokens/${encodeURIComponent(credentialId)}/revoke`,
      undefined,
      { ...config, cache: 'no-store', schema: DelegatedCredentialSummarySchema }
    ),
};
