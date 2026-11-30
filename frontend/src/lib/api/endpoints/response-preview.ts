import {
  type ResponsePreviewRequest,
  ResponsePreviewRequestSchema,
} from '@/lib/validation/response-preview.schema';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type ResponsePreview = components['schemas']['ResponsePreview'];
export type ScalarSourceEvidence = ResponsePreview['sources'][number];

export const responsePreviewAPI = {
  preview: (experimentId: string, body: ResponsePreviewRequest, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/responses/preview',
      {
        params: { path: { experiment_id: experimentId } },
        body: ResponsePreviewRequestSchema.parse(body),
      },
      config
    ),
};
