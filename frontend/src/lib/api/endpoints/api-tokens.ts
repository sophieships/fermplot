import {
  type DelegatedCredentialCreate,
  DelegatedSecretSchema,
} from '@/lib/validation/delegated-credentials.schema';
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type DelegatedCredentialCreated = components['schemas']['DelegatedCredentialCreated'];
export type DelegatedCredentialSummary = components['schemas']['DelegatedCredentialSummary'];

function checkSecret(result: DelegatedCredentialCreated): DelegatedCredentialCreated {
  if (result === null) return result;
  const secret = DelegatedSecretSchema.safeParse(result.secret);
  if (!secret.success) throw new ValidationError('Response validation failed', secret.error);
  if (result.secret_available !== (secret.data !== null)) {
    throw new ValidationError('Response validation failed', [
      { message: 'secret_available must agree with the presence of a secret' },
    ]);
  }
  return result;
}

export const apiTokensAPI = {
  list: (config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/api-tokens',
      {},
      {
        ...config,
        cache: 'no-store',
        schema: undefined,
      }
    ),
  create: (body: DelegatedCredentialCreate, key: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/api-tokens',
      { body, params: { header: { 'Idempotency-Key': key } } },
      {
        ...config,
        cache: 'no-store',
        // Creation is the show-once exception to receipt replay: a retry of the same key
        // answers `secret_available: false`, so the client must never retry it silently.
        retry: { times: 1 },
        schema: undefined,
        headers: undefined,
      }
    ).then(checkSecret),
  revoke: (credentialId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/api-tokens/{token_id}/revoke',
      { params: { path: { token_id: credentialId } } },
      { ...config, cache: 'no-store', schema: undefined, body: undefined }
    ),
  revokeInWorkspace: (credentialId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/workspace-api-tokens/{token_id}/revoke',
      { params: { path: { token_id: credentialId } } },
      { ...config, cache: 'no-store', schema: undefined, body: undefined }
    ),
};
