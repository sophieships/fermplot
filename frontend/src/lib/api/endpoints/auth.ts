import { type Principal, PrincipalSchema } from '@/lib/validation/auth.schema';
import { apiClient } from '../client';

export const authAPI = {
  me: () => apiClient.get<Principal>('/auth/me', { schema: PrincipalSchema }),
};
