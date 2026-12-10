import { useQuery } from '@tanstack/react-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { runKeys } from '@/lib/run-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';

export function useRunFactCatalog(catalog: 'eventKinds' | 'operationModes', enabled = true) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: runKeys.factCatalog(scopeKey, catalog),
    queryFn: ({ signal }) => runsAPI[catalog]({ signal }),
    enabled,
  });
}
