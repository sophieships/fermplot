import { useQueries } from '@tanstack/react-query';
import { speciesAPI } from '@/lib/api/endpoints/species';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

export function useClosureSpecies(codes: readonly string[]) {
  const { scopeKey } = useCurrentUser();
  const unique = [...new Set(codes)].sort();
  const queries = useQueries({
    queries: unique.map((code) => ({
      queryKey: ['species', scopeKey, { name: code }],
      queryFn: async ({ signal }: { signal: AbortSignal }) => {
        const data = await speciesAPI.list({ name: code }, { signal });
        return { code, species: data.species.find((row) => row.code === code) };
      },
      retry: retryUnlessRefused,
    })),
  });
  return {
    data: new Map(
      queries.flatMap(({ data }) => (data ? [[data.code, data.species] as const] : []))
    ),
    error: queries.find((query) => query.error)?.error,
    refetch: () => Promise.all(queries.map((query) => query.refetch())),
  };
}
