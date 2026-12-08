import {
  ResponsePreviewRequestSchema,
  type ResponsePreviewRequest as ScalarPreviewRequest,
} from '@/lib/validation/response-preview.schema';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type ResponsePreview = components['schemas']['ResponsePreview'];
export type BalanceResponsePreview = components['schemas']['BalanceResponsePreview'];
export type ScalarSourceEvidence = ResponsePreview['sources'][number];
type BalancePreviewRequest = components['schemas']['BalancePreviewRequest'];
export type ResponsePreviewRequest = {
  run_id: string;
  spec: ScalarPreviewRequest['spec'] | BalancePreviewRequest['spec'];
};

export const responsePreviewAPI = {
  preview: (experimentId: string, body: ResponsePreviewRequest, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/responses/preview',
      {
        params: { path: { experiment_id: experimentId } },
        body:
          body.spec.schema_version === 2
            ? { run_id: body.run_id, spec: body.spec }
            : ResponsePreviewRequestSchema.parse(body),
      },
      config
    ),
};
