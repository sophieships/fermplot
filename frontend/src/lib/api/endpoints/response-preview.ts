import {
  type ResponsePreview,
  type ResponsePreviewRequest,
  ResponsePreviewRequestSchema,
  ResponsePreviewSchema,
} from '@/lib/validation/response-preview.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export const responsePreviewAPI = {
  /**
   * Evaluates one unsaved specification against one run and saves nothing. The request is
   * validated against the closed grammar before it is sent, and never retried: each attempt
   * takes a preparation slot, and the server's own deadline runs from the first admission.
   */
  preview: (experimentId: string, body: ResponsePreviewRequest, config: RequestConfig = {}) =>
    apiClient.post<ResponsePreview>(
      `/experiments/${encodeURIComponent(experimentId)}/responses/preview`,
      ResponsePreviewRequestSchema.parse(body),
      { ...config, retry: { times: 1 }, schema: ResponsePreviewSchema }
    ),
};
