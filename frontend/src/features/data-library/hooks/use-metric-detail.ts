import { useQuery } from '@tanstack/react-query';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { useCurrentUser } from '@/providers/auth-provider';

export function useMetricDetail(code: string | null) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['metric', scopeKey, code],
    queryFn: () => metricsAPI.get(code!),
    enabled: !!code,
  });
}
