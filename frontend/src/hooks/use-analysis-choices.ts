import { useQuery } from '@tanstack/react-query';
import { analysisChoicesAPI } from '@/lib/api/endpoints/analysis-choices';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

export function useAnalysisChoices(enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['analysis-choices', scopeKey],
    queryFn: ({ signal }) => analysisChoicesAPI.list({ signal }),
    enabled,
    retry: retryUnlessRefused,
    staleTime: Infinity,
  });
}
