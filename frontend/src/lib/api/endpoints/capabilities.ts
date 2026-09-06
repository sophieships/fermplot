import { apiClient } from '../client';
import type { RequestConfig } from '../types';
import {
  SessionCapabilitiesSchema,
  type SessionCapabilities,
} from '@/lib/validation/capabilities.schema';

export const capabilitiesAPI = {
  get: (config: RequestConfig = {}) =>
    apiClient.get<SessionCapabilities>('/capabilities', {
      ...config,
      cache: 'no-store',
      retry: { times: 1 },
      schema: SessionCapabilitiesSchema,
    }),
};
