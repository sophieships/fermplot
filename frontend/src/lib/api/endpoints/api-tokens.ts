import { z } from 'zod';
import {
  type DelegatedCredentialCreate,
  DelegatedSecretSchema,
} from '@/lib/validation/delegated-credentials.schema';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type DelegatedCredentialCreated = components['schemas']['DelegatedCredentialCreated'];
export type DelegatedCredentialSummary = components['schemas']['DelegatedCredentialSummary'];

const ShowOnceMintSchema = z
  .looseObject({ secret: DelegatedSecretSchema, secret_available: z.boolean() })
  .refine(({ secret, secret_available }) => secret_available === (secret !== null), {
    path: ['secret_available'],
    message: 'secret_available must agree with the presence of a secret',
  });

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
        schema: ShowOnceMintSchema,
        headers: undefined,
      }
    ),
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
