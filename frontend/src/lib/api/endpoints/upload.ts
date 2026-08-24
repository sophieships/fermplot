import { type UploadLimits, UploadLimitsSchema } from '@/lib/validation/upload-limits.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export const uploadAPI = {
  limits: (config: RequestConfig = {}) =>
    apiClient.get<UploadLimits>('/upload/limits', { ...config, schema: UploadLimitsSchema }),
};
