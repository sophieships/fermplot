import {
  type UploadDestinationAccepted,
  UploadDestinationAcceptedSchema,
} from '@/lib/validation/upload-destination.schema';
import { type UploadLimits, UploadLimitsSchema } from '@/lib/validation/upload-limits.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export const uploadAPI = {
  limits: (config: RequestConfig = {}) =>
    apiClient.get<UploadLimits>('/upload/limits', { ...config, schema: UploadLimitsSchema }),

  // The same multipart with the same key is an exact replay and answers the original
  // receipt; the caller owns the key and must mint a new one for any changed part.
  toDestination: (formData: FormData, key: string, etag: string, config: RequestConfig = {}) =>
    apiClient.upload<UploadDestinationAccepted>('/upload', formData, {
      ...config,
      headers: {
        ...(config.headers as Record<string, string> | undefined),
        'Idempotency-Key': key,
        'If-Match': etag,
      },
      schema: UploadDestinationAcceptedSchema,
    }),
};
