import { useQuery } from '@tanstack/react-query';
import { metricsAPI } from '@/lib/api/endpoints/metrics';

export function useMetricDetail(code: string | null) {
  return useQuery({
    queryKey: ['metric', code],
    queryFn: () => metricsAPI.get(code!),
    enabled: !!code,
  });
}
