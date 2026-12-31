import { useCurrentUser } from '@/providers/auth-provider';

interface UseMetricsAdminResult {
  isAdmin: boolean;
  isLoading: boolean;
}

export function useMetricsAdmin(): UseMetricsAdminResult {
  const { principal, isLoading } = useCurrentUser();
  return {
    isAdmin: principal?.platform_roles.includes('admin') ?? false,
    isLoading,
  };
}
