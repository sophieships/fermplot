import {
  type SessionCapabilities,
  SessionCapabilitiesSchema,
} from '@/lib/validation/capabilities.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export const capabilitiesAPI = {
  get: (config: RequestConfig = {}) =>
    apiClient.get<SessionCapabilities>('/capabilities', {
      ...config,
      cache: 'no-store',
      schema: SessionCapabilitiesSchema,
    }),
};
