import { type Principal, PrincipalSchema } from '@/lib/validation/auth.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export const authAPI = {
  me: (workspaceId: string | null = null, config: RequestConfig = {}) =>
    apiClient.get<Principal>('/auth/me', {
      ...config,
      workspaceId,
      schema: PrincipalSchema,
    }),
};
