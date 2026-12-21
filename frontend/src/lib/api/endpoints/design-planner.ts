import type { components } from '../generated/openapi';
import { openapiVersionedPost } from '../openapi-client';
import { requireVersionedPage } from './experiment-design';

export type DesignProposalRequest = components['schemas']['PlannerRequest'] & { effect: number };
export type DesignProposalPreview = components['schemas']['PlannerPreview'];

export async function previewDesign(id: string, body: DesignProposalRequest, signal: AbortSignal) {
  const response = await openapiVersionedPost(
    '/api/experiments/{experiment_id}/design-proposals/preview',
    { params: { path: { experiment_id: id } }, body },
    { signal }
  );
  return requireVersionedPage(id, response);
}
