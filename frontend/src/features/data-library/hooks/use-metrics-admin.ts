'use client';

import { useCurrentUser } from '@/providers/auth-provider';

interface UseMetricsAdminResult {
  isAdmin: boolean;
  isLoading: boolean;
}

export function useMetricsAdmin(): UseMetricsAdminResult {
  const { hasRole, isLoading } = useCurrentUser();
  return {
    isAdmin: hasRole('admin'),
    isLoading,
  };
}
