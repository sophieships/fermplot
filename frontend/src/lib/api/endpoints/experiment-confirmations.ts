import type { components, operations } from '../generated/openapi';
import { openapiConditional, openapiRequest } from '../openapi-client';
import { requireVersionedPage } from './experiment-design';

export type Confirmation = components['schemas']['ConfirmationRead'];
export type CommitConfirmation =
  operations['commit_experiment_confirmation']['requestBody']['content']['application/json'];

const path = '/api/experiments/{experiment_id}/effects/confirmations';

export const experimentConfirmationsAPI = {
  list: async (id: string, offset: number, signal: AbortSignal) =>
    requireVersionedPage(
      id,
      await openapiConditional(
        path,
        {
          cache: 'no-store',
          params: { path: { experiment_id: id }, query: { limit: 5, offset } },
        },
        { signal }
      )
    ),
  commit: (id: string, body: CommitConfirmation, key: string, etag: string) =>
    openapiRequest(
      'post',
      path,
      {
        cache: 'no-store',
        params: {
          path: { experiment_id: id },
          header: { 'Idempotency-Key': key, 'If-Match': etag },
        },
        body,
      },
      { timeout: 90_000 }
    ),
};
