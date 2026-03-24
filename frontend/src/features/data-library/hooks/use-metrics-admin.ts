'use client';

import { useCurrentUser } from '@/providers/auth-provider';

export function useMetricsAdmin() {
  return useCurrentUser().hasRole('admin');
}
